// SPDX-License-Identifier: Apache-2.0
//
// The original P33 publication and P9 completion are independent real
// receipts. Neither one alone returns the integrated serial lease.
#include "Vtb_dxa_v2_guarded_descriptor_service_top.h"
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
using Row = std::array<Byte, 32>;
using Beat = std::array<Byte, 64>;
using Code = std::array<Byte, 72>;
using Record = std::array<Byte, 128>;
constexpr Word src_base = 0x23d, payload_lo = 0x200, payload_hi = 0x380, slot = 0x180;
constexpr unsigned selected = 5, canary_cta = 2, read_tag = 0xd0, request_bytes = 20;
constexpr unsigned hold_edges = 8, limit = 16000, wait_limit = 2500;
constexpr unsigned withheld = std::numeric_limits<unsigned>::max();
constexpr unsigned p33_accepted = 0, p33_bad_context = 1, p33_fetch_rejected = 4, p32_bad_span = 4;
constexpr unsigned success = 0, transfer_fail = 2, gmem_error = 3;
constexpr std::array<Word, 5> words{0x6107bf99, 0xe0214d32, 0x8401cc11, 0x9a5f0023, 0x4dbb25ed};
constexpr std::array<unsigned, 9> stock_rows{0,1,2,3,8,9,10,11,127};

// Independent LE128 encodings, fixed before the modeled physical writes.
constexpr char reject_hex[] =
    "44584132010102003d0200000000000005000000000000000000050000000000"
    "0000000000000000000000000000000000000000000000000001000000000000"
    "0000000000000000000000000000000000000000000000000000000000001400"
    "0000000000000000000000000000000000000000000000000000000000000000";
constexpr char good_hex[] =
    "44584132010102003d0200000000000005000000000000000000050000000000"
    "0000000000000000000000000000000000000000000000000400000000000000"
    "0000000000000000000000000000000000000000000000000000000000001400"
    "0000000000000000000000000000000000000000000000000000000000000000";
constexpr char partial_hex[] =
    "44584132010102003d0200000000000006000000000000000000050000000000"
    "0000000001000000000000000000000000000000000000000400000000000000"
    "0000000000000000000000000000000000000000000000000000000000001400"
    "0000000000000000000000000000000000000000000000000000000000000000";

struct Job {
    enum Kind { Reject, Good, Partial, Overlap } kind;
    const char* name;
    unsigned tag, meta, shape, origin, stride, dst, dst_lo, dst_hi;
    unsigned publish_status, fetch_status;
    bool publishes_record() const { return kind != Overlap; }
    bool child() const { return kind == Good || kind == Partial; }
    unsigned source_count() const { return kind == Good ? 5 : kind == Partial ? 3 : 0; }
    unsigned payload_count() const { return kind == Good ? 6 : kind == Partial ? 3 : 0; }
    unsigned good_elements() const { return kind == Good ? 5 : kind == Partial ? 2 : 0; }
    unsigned stowed(unsigned cta) const { return cta != 1 ? 4*good_elements() : 0; }
    unsigned child_outcome() const { return kind == Partial ? transfer_fail : success; }
    unsigned child_status() const { return kind == Partial ? gmem_error : 0; }
    unsigned payload_beat(unsigned i) const { return kind == Good && i == 0 ? 8 : 9; }
};
constexpr std::array<Job, 4> jobs{{
    {Job::Reject,"fetched-reject",0x37,slot,5,0,256,0x03c,0x000,0x100,p33_fetch_rejected,p32_bad_span},
    {Job::Good,"publication-first",0xa7,slot,5,0,4,0x03c,0x000,0x100,p33_accepted,0},
    {Job::Partial,"aggregate-first-media-fail",0xe7,slot,6,1,4,0x13c,0x100,0x180,p33_accepted,0},
    {Job::Overlap,"queued-overlap-reject",0x59,0x240,5,0,4,0x1bc,0x180,0x200,p33_bad_context,0},
}};
static_assert(src_base + 4*256 + 4 == 0x641 && 0x641 > payload_hi);
static_assert(src_base + 4*4 + 4 == 0x251 && src_base + 5*4 + 4 == 0x255);

unsigned nibble(char c) {
    if (c >= '0' && c <= '9') return unsigned(c - '0');
    if (c >= 'a' && c <= 'f') return unsigned(c - 'a') + 10;
    throw std::runtime_error("invalid fixture hex");
}
template <std::size_t N, std::size_t M>
std::array<Byte, N> literal(const char (&hex)[M]) {
    static_assert(M == 2*N+1);
    std::array<Byte, N> r{};
    for (unsigned i = 0; i < N; ++i) r[i] = Byte(16*nibble(hex[2*i]) + nibble(hex[2*i+1]));
    return r;
}
template <std::size_t N, typename Wide>
std::array<Byte, N> unpack(const Wide& value) {
    std::array<Byte, N> b{};
    for (unsigned i = 0; i < N; ++i) b[i] = Byte(value[i/4] >> (8*(i%4)));
    return b;
}
template <std::size_t N, typename Wide>
void pack(Wide& value, const std::array<Byte, N>& b) {
    static_assert(N%4 == 0);
    for (unsigned w = 0; w < N/4; ++w) {
        Word result = 0;
        for (unsigned i = 0; i < 4; ++i) result |= Word(b[4*w+i]) << (8*i);
        value[w] = result;
    }
}
Code encode(const Beat& bytes) {
    Code out{};
    for (unsigned w = 0; w < 8; ++w) {
        std::array<unsigned, 73> b{};
        unsigned j = 0;
        for (unsigned pos = 1; pos <= 71; ++pos)
            if (pos & (pos-1)) {
                b[pos] = (bytes[8*w+j/8] >> (j%8)) & 1;
                ++j;
            }
        for (unsigned mask = 1; mask <= 64; mask <<= 1)
            for (unsigned pos = 1; pos <= 71; ++pos)
                if ((pos & mask) && pos != mask) b[mask] ^= b[pos];
        for (unsigned pos = 1; pos <= 71; ++pos) b[72] ^= b[pos];
        for (unsigned i = 0; i < 72; ++i) out[9*w+i/8] |= Byte(b[i+1] << (i%8));
    }
    return out;
}
Byte source_byte(unsigned addr) {
    if (addr >= src_base && addr < src_base + 20) {
        const unsigned o = addr - src_base;
        return Byte(words[o/4] >> (8*(o%4)));
    }
    return Byte(((addr * 113) ^ (addr >> 4)) ^ 0x47);
}
Beat source_beat(unsigned beat) {
    Beat out{};
    for (unsigned i = 0; i < 64; ++i) out[i] = source_byte(64*beat+i);
    return out;
}
Row sentinel(unsigned cta, unsigned row) {
    Row out{};
    for (unsigned i = 0; i < out.size(); ++i)
        out[i] = Byte(0x65 + 23*cta + 13*row + 7*i);
    return out;
}
struct Flight {
    unsigned port, beat, client_tag, ordinal;
    bool write, error;
    bool native = false, cas = false, paid = false, returned = false;
    unsigned native_tag = 0, phy_token = 0, due = withheld;
    Code code{};
};
struct Lsu {
    unsigned cta, row, tag;
    bool write, accepted = false, complete = false, held = false;
};
struct PendingRow {
    unsigned cta, element, row, mask;
    Row data;
    bool written = false;
};
struct Progress {
    unsigned launch = 0, pub_result = 0, child = 0, agg = 0, outer = 0;
    unsigned fetch = 0, fetch_result = 0, expect = 0, done = 0, retire = 0;
    unsigned src_req = 0, src_rsp = 0, ingress = 0, bank = 0, commit = 0, cta = 0;
    bool pub_held = false, agg_held = false, outer_held = false;
    std::array<unsigned, 3> req{}, rsp{};
};
struct Totals {
    unsigned launches = 0, pub_results = 0, children = 0, agg = 0, outer = 0;
    unsigned fetch = 0, fetch_result = 0, expect = 0, done = 0, retire = 0, cta = 0;
    unsigned src_req = 0, src_rsp = 0, ingress = 0, bank = 0, commit = 0, byte_lanes = 0;
    unsigned native_req = 0, native_rsp = 0, phy_rd = 0, phy_wr = 0, phy_rsp = 0, phy_error = 0;
    unsigned backing_writes = 0, backing_reads = 0, stock_seed = 0, stock_read = 0, stock_hold = 0;
    unsigned queued = 0, pub_first = 0, agg_first = 0, publisher_idle_fence = 0;
    unsigned held_payload = 0, held_partial_error = 0, held_pub = 0, held_agg = 0, held_outer = 0;
    std::array<unsigned, 3> req{}, rsp{};
    std::array<unsigned, 2> lanes{};
};

class Bench {
    VerilatedContext ctx;
    Vtb_dxa_v2_guarded_descriptor_service_top d{&ctx};
    const std::array<Record, 3> records{literal<128>(reject_hex), literal<128>(good_hex), literal<128>(partial_hex)};
    std::array<Code, 2> backing{encode(source_beat(6)), encode(source_beat(7))};
    std::array<std::array<Row, 128>, 3> image{};
    std::optional<Flight> flight;
    std::optional<PendingRow> row_pending;
    std::optional<Lsu> lsu;
    const Job* current = nullptr;
    Progress p{};
    Totals total{};
    unsigned cycles = 0, checks = 0, lsu_tag = 0;

    void check(bool pass, const char* what) {
        ++checks;
        if (!pass)
            throw std::runtime_error(std::string(current ? current->name : "stock/idle") +
                                     ": " + what + " at cycle " + std::to_string(cycles));
    }
    Beat metadata(unsigned ordinal) const {
        Beat out{};
        for (unsigned i = 0; i < 64; ++i) out[i] = records.at(current->kind)[64*ordinal+i];
        return out;
    }
    void command(const Job& j) {
        d.publish_valid = 1;
        d.publish_tag = j.tag;
        d.publish_desc_addr = j.meta;
        d.publish_desc_window_base = j.meta;
        d.publish_desc_window_end = j.meta + 128;
        d.publish_payload_window_base = payload_lo;
        d.publish_payload_window_end = payload_hi;
        d.publish_lmem_base = j.dst;
        d.publish_lmem_window_base = j.dst_lo;
        d.publish_lmem_window_end = j.dst_hi;
        d.publish_cta_mask = selected;
        d.publish_rank = 1;
        d.publish_elem_log2 = 2;
        d.publish_source_base = src_base;
        d.publish_shape = j.shape;
        d.publish_extent = 5;
        d.publish_origin = j.origin;
        for (unsigned i = 0; i < 5; ++i) d.publish_strides[i] = i ? 0 : j.stride;
        d.publish_expected_bytes = request_bytes;
        d.publish_oob_fill = d.publish_swizzle = d.publish_im2col = d.publish_batch = 0;
        d.publish_step = d.publish_dilation = d.publish_pad = 0;
        d.publish_decompress = d.publish_codec = d.publish_input_bytes = 0;
    }
    void drive_phy() {
        d.phy_cmd_ready = 3;
        d.phy_cpl_valid = d.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < 2; ++lane) {
            d.phy_cpl_token[lane] = 0;
            pack(d.phy_cpl_rcode[lane], Code{});
        }
        if (flight && flight->cas && !flight->paid && flight->due <= cycles) {
            const auto& f = *flight;
            const unsigned lane = f.beat & 1;
            d.phy_cpl_valid = 1u << lane;
            if (f.error) d.phy_cpl_error = 1u << lane;
            d.phy_cpl_token[lane] = f.phy_token;
            if (!f.write) pack(d.phy_cpl_rcode[lane], f.code);
        }
    }
    void observe_outer() {
        if (p.outer_held) check(d.rsp_valid, "outer held completion disappeared");
        if (current && p.launch && !p.outer) {
            check(d.lease_valid && d.lease_tag == current->tag && d.lease_desc_addr == current->meta &&
                  d.lease_payload_window_base == payload_lo && d.lease_payload_window_end == payload_hi &&
                  d.lease_lmem_base == current->dst && d.lease_lmem_window_base == current->dst_lo &&
                  d.lease_lmem_window_end == current->dst_hi && d.lease_cta_mask == selected &&
                  bool(d.lease_child_admitted) == bool(p.child),
                  "lease owner/meta/payload/LMEM/child state changed during another offer");
            check(!d.publish_ready && !d.leaf_publish_valid,
                  "next host/child publication offered before outer lease retirement");
            if (d.publish_valid && p.pub_result && d.leaf_publish_ready) ++total.publisher_idle_fence;
        }
        check(!d.lease_protocol_fault && !d.publish_protocol_fault && !d.fetch_protocol_fault &&
              !d.service_guard_protocol_fault && !d.receiver_protocol_fault && !d.dispatch_protocol_fault &&
              !d.guard_protocol_fault && !d.phy_protocol_fault && !d.service_read_poison &&
              !d.hbm_corrected_pulse && !d.refresh_overdue, "unexpected protocol/correction/refresh fault");
        if (!d.rsp_valid) return;
        check(current && p.launch == 1 && !p.outer && p.pub_result == 1 &&
              p.agg == unsigned(current->child()) && !flight && !row_pending,
              "outer terminal before actual owned private obligations");
        const auto& j = *current;
        check(d.rsp_tag == j.tag && d.rsp_publish_status == j.publish_status &&
              d.rsp_publish_committed_bytes == (j.publishes_record() ? 128u : 0u) &&
              bool(d.rsp_fetch_valid) == j.publishes_record() && d.rsp_fetch_status == j.fetch_status &&
              d.rsp_fetch_meta_beats == (j.publishes_record() ? 2u : 0u) && !d.rsp_fetch_corrected &&
              bool(d.rsp_child_valid) == j.child() && !d.rsp_lease_protocol_fault &&
              d.rsp_agg_cta_mask == (j.child() ? selected : 0u) &&
              d.rsp_agg_notified_mask == (j.child() ? selected : 0u) &&
              d.rsp_agg_outcome == j.child_outcome() && d.rsp_agg_status == j.child_status() &&
              !d.rsp_agg_codec_status,
              "outer did not preserve true publish and separately qualified aggregate outcome");
        for (unsigned c = 0; c < 3; ++c)
            check(d.rsp_agg_bytes[c] == j.stowed(c), "outer original per-CTA committed prefix changed");
        p.outer_held = !d.rsp_ready;
        if (d.rsp_ready) { ++p.outer; ++total.outer; }
        else ++total.held_outer;
    }
    Beat response_bytes() const {
        const auto& f = *flight;
        if (f.write || f.error) return {};
        return f.port == 1 ? metadata(f.ordinal) : source_beat(f.beat);
    }
    void observe_physical_return() {
        const unsigned fires = d.phy_cpl_valid & d.phy_cpl_ready;
        if (!fires) return;
        check(flight && flight->cas && !flight->paid, "actual PHY result lacked live accepted CAS");
        auto& f = *flight;
        const unsigned lane = f.beat & 1;
        check(fires == (1u << lane) && d.phy_cpl_token[lane] == f.phy_token &&
              bool(d.phy_cpl_error & (1u << lane)) == f.error, "actual PHY token/error wrong");
        if (f.write) {
            check(f.port == 0 && !f.error, "metadata write accepted wrong port/error");
            backing[f.ordinal] = f.code; // Store only genuinely transmitted encoded write bytes.
            ++total.backing_writes;
        }
        if (f.error)
            check(current->kind == Job::Partial && f.port == 2 && f.ordinal == 2 &&
                  p.commit == 4 && p.bank == 4 && p.src_rsp == 2 && !p.done,
                  "real late media error not after two genuine selected commits per CTA");
        f.paid = true;
        ++total.phy_rsp;
        total.phy_error += f.error;
    }
    void observe_native_return() {
        if (!d.native_rsp_valid) return;
        check(flight && flight->native && flight->paid && !flight->returned, "native return before real PHY, or duplicate");
        auto& f = *flight;
        check(d.native_rsp_tag == f.native_tag && d.native_rsp_write == f.write &&
              bool(d.native_rsp_error) == f.error && !d.native_rsp_corrected &&
              unpack<64>(d.native_rsp_data) == response_bytes(), "native tag/shape/data/error mismatch");
        if (d.native_rsp_ready) { f.returned = true; ++total.native_rsp; }
    }
    void observe_guard_returns() {
        const auto accept = [&](unsigned port, bool valid, bool ready, unsigned op, unsigned tag,
                                bool corrected, bool error, const auto& data) {
            if (!valid) return;
            check(flight && flight->port == port && flight->returned, "guard result before actual native terminal");
            const auto& f = *flight;
            check(tag == f.client_tag && op == unsigned(f.write) && corrected == false && error == f.error &&
                  unpack<64>(data) == response_bytes(), "guard original tag/op/decoded bytes/error");
            if (ready) {
                ++p.rsp[port];
                ++total.rsp[port];
                flight.reset();
            }
        };
        accept(0,d.write_rsp_valid,d.write_rsp_ready,d.write_rsp_op,d.write_rsp_tag,
               d.write_rsp_corrected,d.write_rsp_error,d.write_rsp_data);
        accept(1,d.meta_rsp_valid,d.meta_rsp_ready,d.meta_rsp_op,d.meta_rsp_tag,
               d.meta_rsp_corrected,d.meta_rsp_error,d.meta_rsp_data);
        accept(2,d.guard_rsp_valid,d.guard_rsp_ready,d.guard_rsp_op,d.guard_rsp_tag,
               d.guard_rsp_corrected,d.guard_rsp_error,d.guard_rsp_data);
        check(bool(d.guard_rsp_write) == (d.guard_rsp_op != 0), "actual payload guard operation monitor");
    }
    void observe_guard_requests() {
        const auto accept = [&](unsigned port, bool valid, bool ready, unsigned op, unsigned beat,
                                unsigned tag, std::uint64_t mask, const auto& data) {
            if (!valid) return;
            check(current && p.launch && !p.outer && p.req[port] == p.rsp[port], "extra/unowned raw guard offer");
            const auto& j = *current;
            const auto ordinal = p.req[port];
            const bool write = port == 0;
            bool error = false;
            if (port == 0) {
                check(j.publishes_record() && ordinal < 2 && !p.fetch && beat == j.meta/64+ordinal &&
                      tag == total.req[0] && mask == UINT64_MAX && unpack<64>(data) == metadata(ordinal),
                      "actual metadata write wrong bytes/shape/ordering or while lease closed");
            } else if (port == 1) {
                check(j.publishes_record() && p.rsp[0] == 2 && p.fetch && ordinal < 2 &&
                      beat == j.meta/64+ordinal && tag == total.req[1],
                      "actual metadata read before both write ACKs, or wrong slot/tag");
            } else {
                check(p.child && j.child() && ordinal < j.payload_count() &&
                      p.src_req > p.src_rsp && beat == j.payload_beat(ordinal) && tag == read_tag,
                      "payload native offer before admitted child or wrong address/tag");
                error = j.kind == Job::Partial && ordinal == 2;
            }
            check(op == unsigned(write) && (write || (!mask && unpack<64>(data) == Beat{})),
                  "unexpected guard RMW/SCRUB or READ write payload");
            if (!ready) return;
            check(!flight, "overlapping guard debt in prescribed serial fixture");
            flight = Flight{port, beat, tag, ordinal, write, error};
            ++p.req[port];
            ++total.req[port];
        };
        accept(0,d.write_req_valid,d.write_req_ready,d.write_req_op,d.write_req_beat,
               d.write_req_tag,d.write_req_strobe,d.write_req_data);
        accept(1,d.meta_req_valid,d.meta_req_ready,d.meta_req_op,d.meta_req_beat,
               d.meta_req_tag,d.meta_req_strobe,d.meta_req_data);
        accept(2,d.guard_req_valid,d.guard_req_ready,d.guard_req_op,d.guard_req_beat,
               d.guard_req_tag,d.guard_req_strobe,d.guard_req_data);
    }
    void observe_native_request() {
        if (!d.native_req_valid) return;
        check(flight && !flight->native, "unexpected native READ/RMW/WRITE or duplicate offer");
        auto& f = *flight;
        check(d.native_req_beat == f.beat && bool(d.native_req_write) == f.write &&
              unpack<64>(d.native_req_data) == (f.write ? metadata(f.ordinal) : Beat{}),
              "native request lost accepted guard address/data/direction");
        if (d.native_req_ready) { f.native = true; f.native_tag = d.native_req_tag; ++total.native_req; }
    }
    void observe_physical_command() {
        for (unsigned lane = 0; lane < 2; ++lane) {
            if (!(d.phy_cmd_valid & (1u << lane))) continue;
            const unsigned op = d.phy_cmd_op[lane];
            if (op != 2 && op != 3) continue;
            const unsigned addr = (((unsigned(d.phy_cmd_row[lane])*8 + d.phy_cmd_bank[lane])*64 +
                                   d.phy_cmd_col[lane])*2) + lane;
            check(flight && flight->native && !flight->cas && flight->beat == addr && (op == 3) == flight->write,
                  "actual issued PHY address/direction not the real guard debt");
            if (!(d.phy_cmd_ready & (1u << lane))) continue;
            auto& f = *flight;
            f.cas = true;
            f.phy_token = d.phy_cmd_token[lane];
            const bool held = f.port == 2 &&
                ((current->kind == Job::Good && f.ordinal == 0) || f.error);
            f.due = held ? withheld : cycles + 2;
            if (f.write) {
                f.code = unpack<72>(d.phy_cmd_wcode[lane]);
                check(f.code == encode(metadata(f.ordinal)), "actual physical WCODE differs from independent LE128 record");
                ++total.phy_wr;
            } else {
                if (f.port == 1) {
                    f.code = backing[f.ordinal];
                    check(f.code == encode(metadata(f.ordinal)),
                          "real P32 physical backing was not populated by this publication");
                    ++total.backing_reads;
                } else f.code = encode(source_beat(f.beat));
                ++total.phy_rd;
            }
            ++total.lanes[lane];
        }
    }

    void observe_publication_chain() {
        if (d.fetch_valid) {
            check(current && current->publishes_record() && p.rsp[0] == 2 && !p.fetch &&
                  d.fetch_tag == current->tag && d.fetch_desc_addr == current->meta &&
                  d.fetch_desc_window_base == current->meta && d.fetch_desc_window_end == current->meta+128 &&
                  d.fetch_payload_window_base == payload_lo && d.fetch_payload_window_end == payload_hi &&
                  d.fetch_lmem_base == current->dst && d.fetch_lmem_window_base == current->dst_lo &&
                  d.fetch_lmem_window_end == current->dst_hi && d.fetch_cta_mask == selected,
                  "actual P33 -> P32 accepted descriptor context");
            if (d.fetch_ready) { ++p.fetch; ++total.fetch; }
        }
        if (d.dxa_cmd_valid)
            check(current && current->child() && p.fetch && p.rsp[1] == 2 && !p.child &&
                  d.dxa_cmd_tag == current->tag && d.dxa_cmd_rank == 1 && d.dxa_cmd_elem_log2 == 2 &&
                  d.dxa_cmd_source_base == src_base && d.dxa_cmd_lmem_base == current->dst &&
                  d.dxa_cmd_shape == current->shape && d.dxa_cmd_extent == 5 &&
                  d.dxa_cmd_origin == current->origin && d.dxa_cmd_strides[0] == current->stride &&
                  d.dxa_cmd_cta_mask == selected && d.dxa_cmd_expected_bytes == request_bytes &&
                  !d.dxa_cmd_oob_fill && !d.dxa_cmd_swizzle && !d.dxa_cmd_im2col && !d.dxa_cmd_batch &&
                  !d.dxa_cmd_step && !d.dxa_cmd_dilation && !d.dxa_cmd_pad && !d.dxa_cmd_decompress &&
                  !d.dxa_cmd_codec && !d.dxa_cmd_input_bytes,
                  "actual P32 decoded launch identity/shape/data, or unexpected child");
        const bool launch = d.dxa_cmd_valid && d.dxa_cmd_ready;
        check(launch == bool(d.launch_fire) && launch == bool(d.engine_launch_fire),
              "P32 child acceptance did not join real engine on the same edge");
        if (launch) { ++p.child; ++total.children; }
        if (d.fetch_rsp_valid) {
            check(current && current->publishes_record() && p.fetch && p.rsp[1] == 2 && !p.fetch_result &&
                  d.fetch_rsp_tag == current->tag && d.fetch_rsp_status == current->fetch_status &&
                  d.fetch_rsp_meta_beats == 2 && !d.fetch_rsp_corrected &&
                  p.child == unsigned(current->child()), "actual P32 true receipt vs acceptance/rejection");
            if (d.fetch_rsp_ready) { ++p.fetch_result; ++total.fetch_result; }
        }
        check(bool(d.publication_terminal_fire) == (d.publish_rsp_valid && d.publish_rsp_ready),
              "private P33 terminal tap does not equal real acceptance");
        if (p.pub_held) check(d.publish_rsp_valid, "actual held publisher result withdrew");
        if (!d.publish_rsp_valid) return;
        check(current && p.launch && !p.pub_result && d.publish_rsp_tag == current->tag &&
              d.publish_rsp_status == current->publish_status &&
              d.publish_rsp_committed_bytes == (current->publishes_record() ? 128u : 0u) &&
              bool(d.publish_rsp_fetch_valid) == current->publishes_record() &&
              d.publish_rsp_fetch_status == current->fetch_status &&
              d.publish_rsp_fetch_meta_beats == (current->publishes_record() ? 2u : 0u) &&
              !d.publish_rsp_fetch_corrected && p.fetch_result == unsigned(current->publishes_record()) &&
              bool(d.publish_rsp_ready) == bool(d.publish_terminal_allow),
              "original live P33 result tuple or independent allow");
        p.pub_held = !d.publish_rsp_ready;
        if (p.pub_held) { ++total.held_pub; return; }
        if (current->child() && !p.agg) ++total.pub_first;
        ++p.pub_result;
        ++total.pub_results;
    }
    void observe_payload_byte() {
        if (d.src_valid) {
            check(current && p.child && p.expect && p.src_req < current->source_count() &&
                  d.src_addr == src_base + 4*(current->origin + p.src_req) && d.src_size == 2,
                  "actual byte request geometry or extra read after known source error");
            if (d.src_ready) { ++p.src_req; ++total.src_req; }
        }
        if (d.src_rsp_valid) {
            check(current && p.src_rsp < p.src_req &&
                  p.rsp[2] == p.src_rsp + 1 + unsigned(current->kind == Job::Good),
                  "actual byte result lacked all physical slices");
            const bool error = current->kind == Job::Partial && p.src_rsp == 2;
            const auto expected = error ? Word{0} : words.at(p.src_rsp + current->origin);
            check(bool(d.src_rsp_error) == error && !d.src_rsp_corrected && d.src_rsp_data == expected,
                  "true byte reader little-endian data or matched media failure");
            if (d.src_rsp_ready) { ++p.src_rsp; ++total.src_rsp; }
        }
    }
    void observe_rows() {
        if (d.commit_valid) {
            check(row_pending && row_pending->written && d.commit_id == row_pending->cta && !d.commit_error &&
                  !d.bank_valid && !d.ingress_valid, "row commit offered without earlier true stock write");
            if (d.commit_ready) { row_pending.reset(); ++p.commit; ++total.commit; }
        }
        if (d.ingress_valid) {
            check(current && p.child && p.expect && p.src_rsp >= p.ingress/2+1 &&
                  p.ingress < 2*current->good_elements() && !row_pending,
                  "unexpected/extra actual DXA row write offer");
            const unsigned e = p.ingress / 2;
            const unsigned cta = (p.ingress & 1) ? 2 : 0;
            const unsigned addr = current->dst + 4*e;
            const Word mask = Word{15} << (addr & 31);
            const auto data = unpack<32>(d.ingress_data);
            check(d.ingress_id == cta && d.ingress_row == addr/32 && d.ingress_strb == mask,
                  "true selected CTA/row/byte enable ordering");
            for (unsigned i = 0; i < 4; ++i)
                check(data[(addr & 31)+i] == Byte(words[e+current->origin] >> (8*i)),
                      "actual enabled row byte differs from oracle");
            if (d.ingress_ready) {
                row_pending = PendingRow{cta,e,addr/32,mask,data};
                ++p.ingress; ++total.ingress;
            }
        }
        for (unsigned c = 0; c < 3; ++c) {
            const bool offered = (d.bank_valid >> c) & 1;
            const bool fired = (d.bank_fire >> c) & 1;
            if (offered)
                check(row_pending && row_pending->cta == c && !row_pending->written &&
                      d.bank_row[c] == row_pending->row && d.bank_strb[c] == row_pending->mask,
                      "stock DMA offered a duplicate or another CTA's row during a stall");
            check(fired == bool((d.bank_valid & d.bank_ready) & (1u << c)), "monitor not actual stock DMA fire");
            if (!fired) {
                check(!d.bank_write_mask[c], "physical stock bank strobe without a true DMA grant");
                continue;
            }
            check(row_pending && row_pending->cta == c && !row_pending->written &&
                  d.bank_row[c] == row_pending->row && d.bank_strb[c] == row_pending->mask,
                  "actual stock DMA address/byte masks or owner differ");
            auto& q = *row_pending;
            const auto data = unpack<32>(d.bank_data[c]);
            unsigned bank_mask = 0;
            for (unsigned i = 0; i < 32; ++i)
                if (q.mask & (1u << i)) {
                    check(data[i] == q.data[i], "actual stock bank write byte differs from true ingress");
                    image[c][q.row][i] = data[i];
                    bank_mask |= 1u << (i/8);
                    ++total.byte_lanes;
                }
            check(bank_mask == d.bank_write_mask[c], "real SRAM physical bank strobe differs from data mask");
            q.written = true;
            ++p.bank; ++total.bank;
        }
    }
    void observe_child_terminals() {
        if (d.expect_valid) {
            check(current && p.child && !p.expect && d.expect_tag == current->tag &&
                  d.expect_cta_mask == selected && d.expect_bytes == request_bytes, "real expect identity/extent");
            if (d.expect_fire) { ++p.expect; ++total.expect; }
        }
        check(bool(d.expect_fire) == bool(d.expect_valid && d.expect_ready) &&
              bool(d.done_fire) == bool(d.done_valid && d.done_ready) &&
              bool(d.retire_fire) == bool(d.retire_valid && d.retire_ready), "private actual CTA edge taps");
        if (d.done_valid) {
            check(current && p.expect && p.commit == 2*current->good_elements() && !p.done &&
                  p.src_rsp == current->source_count() && d.done_tag == current->tag &&
                  d.done_cta_mask == selected && d.done_status == current->child_status() &&
                  !d.done_codec_status, "real engine terminal before owned work or status mismatch");
            for (unsigned c = 0; c < 3; ++c)
                check(d.done_bytes[c] == current->stowed(c), "engine true committed count");
            if (d.done_fire) { ++p.done; ++total.done; }
        }
        if (d.retire_valid) {
            check(current && p.done && !p.retire && d.retire_tag == current->tag &&
                  d.retire_cta_mask == selected && d.retire_outcome == current->child_outcome() &&
                  d.retire_status == current->child_status() && !d.retire_codec_status,
                  "real receiver typed retirement mismatch");
            for (unsigned c = 0; c < 3; ++c)
                check(d.retire_bytes[c] == current->stowed(c), "receiver true per-CTA committed count");
            if (d.retire_fire) { ++p.retire; ++total.retire; }
        }
        if (d.cta_valid) {
            check(current && p.retire && !(d.cta_valid & ~selected), "spurious/unarmed or early actual CTA event");
            for (unsigned c = 0; c < 3; ++c) {
                const unsigned bit = 1u << c;
                if (!(d.cta_valid & bit)) continue;
                check(!(p.cta & bit) && d.cta_tag[c] == current->tag &&
                      d.cta_outcome[c] == current->child_outcome() && d.cta_bytes[c] == current->stowed(c),
                      "held true CTA event lost owner/type/own count");
                if (d.cta_ready & bit) { p.cta |= bit; ++total.cta; }
            }
        }
        check(bool(d.aggregate_terminal_fire) == (d.agg_valid && d.agg_ready),
              "actual private aggregate handshake");
        if (p.agg_held) check(d.agg_valid, "true held CTA aggregate withdrew");
        if (!d.agg_valid) return;
        check(current && p.cta == selected && !p.agg && d.agg_tag == current->tag &&
              d.agg_cta_mask == selected && d.agg_notified_mask == selected &&
              d.agg_outcome == current->child_outcome() && d.agg_status == current->child_status() &&
              !d.agg_codec_status && bool(d.agg_ready) == bool(d.aggregate_terminal_allow),
              "actual CTA aggregate miscredited child, tag, mask, error or permit");
        for (unsigned c = 0; c < 3; ++c)
            check(d.agg_bytes[c] == current->stowed(c), "actual original aggregate per-CTA byte count");
        p.agg_held = !d.agg_ready;
        if (p.agg_held) { ++total.held_agg; return; }
        if (!p.pub_result) ++total.agg_first;
        ++p.agg; ++total.agg;
    }
    void observe_lsu() {
        const unsigned accepted = d.lsu_valid & d.lsu_ready;
        if (accepted) {
            check(lsu && accepted == (1u << lsu->cta) && !lsu->accepted && d.lsu_tag == lsu->tag &&
                  d.lsu_row == lsu->row && bool(d.lsu_write) == lsu->write,
                  "actual independent stock LSU input identity");
            lsu->accepted = true;
            if (lsu->write) { lsu->complete = true; ++total.stock_seed; }
        }
        if (lsu && lsu->held)
            check(d.lsu_rsp_valid == (1u << lsu->cta), "stock held readback disappeared");
        if (!d.lsu_rsp_valid) return;
        check(lsu && !lsu->write && lsu->accepted && !lsu->complete &&
              d.lsu_rsp_valid == (1u << lsu->cta), "unowned stock LSU response");
        const unsigned c = lsu->cta;
        check(d.lsu_rsp_tag[c] == lsu->tag && d.lsu_rsp_mask[c] == 0xf &&
              unpack<32>(d.lsu_rsp_data[c]) == image[c][lsu->row],
              "true stock whole-row data/neighbor/CTA1 untouched sentinels");
        lsu->held = !(d.lsu_rsp_ready & (1u << c));
        if (lsu->held) ++total.stock_hold;
        else { lsu->complete = true; ++total.stock_read; }
    }
    void tick() {
        check(cycles < limit, "global model watchdog");
        d.clk = 0;
        drive_phy();
        d.eval();
        observe_outer();
        observe_guard_returns();
        observe_native_return();
        observe_physical_return();
        observe_publication_chain();
        observe_child_terminals();
        observe_rows();
        observe_payload_byte();
        observe_guard_requests();
        observe_native_request();
        observe_physical_command();
        observe_lsu();
        check(bool(d.publish_fire) == (d.publish_valid && d.publish_ready) &&
              bool(d.publish_fire) == (d.leaf_publish_valid && d.leaf_publish_ready),
              "host launch differs from true P33 acceptance");
        if (d.publish_fire) {
            check(current && !p.launch && !d.lease_valid && !d.rsp_valid &&
                  d.publish_tag == current->tag && d.publish_desc_addr == current->meta,
                  "new publish consumed stale lease or same host terminal edge");
            ++p.launch; ++total.launches;
        }
        d.clk = 1;
        d.eval();
        ++cycles;
    }
    template <typename Predicate>
    void wait(Predicate f, const char* failure) {
        for (unsigned i = 0; i < wait_limit && !f(); ++i) tick();
        check(f(), failure);
    }
    void hold(unsigned clocks) { for (unsigned i = 0; i < clocks; ++i) tick(); }
    void stock(unsigned cta, unsigned row, bool write) {
        check(!lsu, "overlapped independent stock access owner");
        lsu = Lsu{cta, row, lsu_tag++ & 255u, write};
        d.lsu_valid = 1u << cta;
        d.lsu_tag = lsu->tag;
        d.lsu_row = row;
        d.lsu_write = write;
        const auto payload = write ? sentinel(cta,row) : Row{};
        pack(d.lsu_wdata,payload);
        if (write) image[cta][row] = payload;
        wait([&] { return lsu->accepted; }, "stock LSU request not accepted");
        d.lsu_valid = 0;
        if (!write) {
            wait([&] { return lsu->held; }, "stock LSU read did not actually hold");
            hold(2);
            d.lsu_rsp_ready = 1u << cta;
            wait([&] { return lsu->complete; }, "held stock LSU read did not accept");
            d.lsu_rsp_ready = 0;
        }
        lsu.reset();
    }
    void start(const Job& j, bool queued, bool pub_allow, bool agg_allow) {
        current = &j;
        p = {};
        d.rsp_ready = 0;
        d.publish_terminal_allow = pub_allow;
        d.aggregate_terminal_allow = agg_allow;
        d.cta_ready = canary_cta;
        if (queued)
            check(d.publish_valid && d.publish_tag == j.tag && d.publish_desc_addr == j.meta &&
                  d.publish_lmem_base == j.dst && d.publish_strides[0] == j.stride,
                  "queued metadata offer was not retained through old owner");
        command(j);
        total.queued += queued;
        wait([&] { return p.launch == 1; }, "owner launch not accepted");
        d.publish_valid = 0;
    }
    void take_outer() {
        wait([&] { return d.rsp_valid; }, "unified actual terminal not produced");
        hold(hold_edges);
        d.rsp_ready = 1;
        wait([&] { return p.outer == 1; }, "held outer result not accepted");
        check(!d.lease_valid && !flight && !row_pending && p.pub_result == 1 &&
              p.child == unsigned(current->child()) && p.agg == p.child &&
              p.expect == p.child && p.done == p.child && p.retire == p.child &&
              p.ingress == 2*current->good_elements() && p.bank == p.ingress && p.commit == p.ingress &&
              p.fetch == unsigned(current->publishes_record()) && p.fetch_result == p.fetch &&
              p.req == p.rsp && p.req[0] == 2*p.fetch && p.req[1] == 2*p.fetch &&
              p.req[2] == current->payload_count() && p.src_req == current->source_count() &&
              p.src_rsp == p.src_req, "exact private debts were not drained at real outer transfer");
        d.rsp_ready = 0;
        current = nullptr;
    }
    void deliver_ctas() {
        wait([&] { return d.cta_valid == selected; }, "real sparse recipient receipts not offered");
        d.cta_ready = canary_cta | 4;
        wait([&] { return p.cta == 4; }, "CTA2 did not independently accept first");
        hold(3);
        check(!d.agg_valid && !d.rsp_valid && d.cta_valid == 1, "CTA0 hold did not delay actual aggregate");
        d.cta_ready = 7;
        wait([&] { return p.cta == selected; }, "held CTA0 did not really accept");
    }
    void publication_first() {
        start(jobs[1], false, true, false);
        wait([&] { return p.pub_result == 1 && flight && flight->port == 2 &&
                         flight->ordinal == 0 && flight->cas; }, "true publication paid before held payload");
        command(jobs[2]);
        for (unsigned i = 0; i < hold_edges; ++i) {
            tick();
            check(flight && !flight->paid && flight->due == withheld && d.service_read_pending &&
                  !p.commit && !p.agg && !d.rsp_valid && d.leaf_publish_ready,
                  "early true P33 receipt released LMEM lease ahead of actual held payload");
            ++total.held_payload;
        }
        flight->due = cycles;
        deliver_ctas();
        wait([&] { return d.agg_valid; }, "real aggregate not observed");
        hold(hold_edges);
        check(d.agg_valid && !d.agg_ready && p.pub_result == 1 && !p.agg &&
              !d.rsp_valid && d.leaf_publish_ready, "P41 reported success on accepted publication alone");
        d.aggregate_terminal_allow = 1;
        take_outer();
    }
    void aggregate_first() {
        start(jobs[2], true, false, true);
        wait([&] { return d.publish_rsp_valid && flight && flight->port == 2 &&
                         flight->ordinal == 2 && flight->cas && p.commit == 4; },
             "actual publication held or first two true partial writes and late CAS not observed");
        command(jobs[3]);
        // These two independent stock LSU reads see the committed first
        // prefix while the real third payload response is still withheld.
        stock(0,10,false);
        stock(2,10,false);
        for (unsigned i = 0; i < hold_edges; ++i) {
            tick();
            check(flight && flight->due == withheld && !flight->paid && d.service_read_pending &&
                  p.commit == 4 && !p.pub_result && !p.agg && !d.agg_valid && !d.rsp_valid,
                  "late payload failure receipt or next launch before real matching PHY terminal");
            ++total.held_partial_error;
        }
        flight->due = cycles;
        deliver_ctas();
        wait([&] { return p.agg == 1; }, "true older media-failed aggregate not accepted");
        hold(hold_edges);
        check(d.publish_rsp_valid && !d.publish_rsp_ready && !p.pub_result && !d.rsp_valid &&
              p.agg == 1, "actual aggregate paid first did not preserve outstanding publication receipt");
        d.publish_terminal_allow = 1;
        take_outer();
    }

public:
    Bench(int argc, char** argv) {
        ctx.commandArgs(argc, argv);
        d.reset = 1;
        d.publish_terminal_allow = d.aggregate_terminal_allow = d.rsp_ready = 0;
        d.cta_ready = canary_cta;
        d.lsu_valid = d.lsu_write = d.lsu_row = d.lsu_tag = d.lsu_rsp_ready = 0;
        pack(d.lsu_wdata,Row{});
        d.phy_cmd_ready = d.phy_cpl_valid = d.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < 2; ++lane) {
            d.phy_cpl_token[lane] = 0;
            pack(d.phy_cpl_rcode[lane],Code{});
        }
        command(jobs[0]); d.publish_valid = 0;
        for (unsigned i = 0; i < 4; ++i) { d.clk = 0; d.eval(); d.clk = 1; d.eval(); }
        d.reset = 0;
    }
    void all() {
        for (unsigned c = 0; c < 3; ++c) for (auto row : stock_rows) stock(c,row,true);
        start(jobs[0],false,true,true); take_outer();
        publication_first();
        aggregate_first();
        start(jobs[3],true,true,true); take_outer();
        for (unsigned c = 0; c < 3; ++c) for (auto row : stock_rows) stock(c,row,false);
        hold(3);
        check(total.launches == 4 && total.pub_results == 4 && total.children == 2 && total.agg == 2 &&
              total.outer == 4 && total.queued == 2 && total.pub_first == 1 && total.agg_first == 1 &&
              total.fetch == 3 && total.fetch_result == 3 && total.expect == 2 && total.done == 2 &&
              total.retire == 2 && total.cta == 4 && total.ingress == 14 && total.bank == 14 &&
              total.commit == 14 && total.byte_lanes == 56 && total.src_req == 8 && total.src_rsp == 8 &&
              total.req == std::array<unsigned,3>{6,6,9} && total.rsp == total.req &&
              total.native_req == 21 && total.native_rsp == 21 &&
              total.phy_rd == 15 && total.phy_wr == 6 && total.phy_rsp == 21 && total.phy_error == 1 &&
              total.lanes == std::array<unsigned,2>{7,14} && total.backing_writes == 6 && total.backing_reads == 6 &&
              total.stock_seed == 27 && total.stock_read == 29 && total.stock_hold >= 58 &&
              total.held_payload == hold_edges && total.held_partial_error == hold_edges &&
              total.held_agg >= hold_edges && total.held_pub >= hold_edges && total.held_outer >= 4*hold_edges &&
              total.publisher_idle_fence >= 2*hold_edges,
              "fixed four-case actual quantum, receipt order, or independent causal holds");
        std::cout << "PASS dxa_v2_guarded_descriptor_service checks=" << checks << " cycles=" << cycles
                  << " launches=" << total.launches << " publish_results=" << total.pub_results
                  << " child_launches=" << total.children << " aggregates=" << total.agg << " outer=" << total.outer
                  << " queued=" << total.queued << " publish_first=" << total.pub_first << " aggregate_first=" << total.agg_first
                  << " fetch=" << total.fetch << " fetch_results=" << total.fetch_result
                  << " expect=" << total.expect << " done=" << total.done << " retire=" << total.retire
                  << " cta_events=" << total.cta << " src_req=" << total.src_req << " src_rsp=" << total.src_rsp
                  << " ingress=" << total.ingress << " bank=" << total.bank << " commits=" << total.commit
                  << " byte_lanes=" << total.byte_lanes << " p0_write=" << total.req[0] << " p1_meta=" << total.req[1]
                  << " p2_payload=" << total.req[2] << " native_req=" << total.native_req << " native_rsp=" << total.native_rsp
                  << " phy_reads=" << total.phy_rd << " phy_writes=" << total.phy_wr << " phy_returns=" << total.phy_rsp
                  << " phy_error=" << total.phy_error << " lane0=" << total.lanes[0] << " lane1=" << total.lanes[1]
                  << " backing_writes=" << total.backing_writes << " backing_reads=" << total.backing_reads
                  << " stock_seed=" << total.stock_seed << " stock_read=" << total.stock_read << " stock_hold=" << total.stock_hold
                  << " payload_hold=" << total.held_payload << " partial_error_hold=" << total.held_partial_error
                  << " publish_hold=" << total.held_pub << " aggregate_hold=" << total.held_agg << " outer_hold=" << total.held_outer
                  << " publisher_idle_fence=" << total.publisher_idle_fence << '\n';
        d.final();
    }
};
}  // namespace

int main(int argc, char** argv) {
    try {
        Bench(argc, argv).all();
    } catch (const std::exception& e) {
        std::cerr << "tb_dxa_v2_guarded_descriptor_service: " << e.what() << '\n';
        return 1;
    }
}

// SPDX-License-Identifier: Apache-2.0
// Observe two resident source reservations on one real serial AXI writer.
#include "Vtb_hbm3e_axi_banked_guarded_rs_span_u64_fill_pair_top.h"
#include <verilated.h>

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Dut = Vtb_hbm3e_axi_banked_guarded_rs_span_u64_fill_pair_top;
using Addr = std::uint64_t;
using Byte = std::uint8_t;
using Beat = std::array<Byte, 64>;
using Code = std::array<Byte, 72>;
#include "p102_rs_codeword_ref.hpp"

constexpr std::array<Addr, 2> base{0x3000, 0x3080};
constexpr std::array<std::uint32_t, 2> epoch{0x0102005a, 0x0202005a};
constexpr unsigned next_a_epoch = 0x0103005a;
constexpr unsigned bulk_id = 0x5a;
constexpr std::uint64_t full = ~std::uint64_t(0);
constexpr unsigned okay = 0, slverr = 2, rs_format = 1;
constexpr unsigned pending = 0, prepared = 1, media = 2;
constexpr unsigned read = 0, write = 1, none = 8;
constexpr unsigned pick(unsigned s) { return 1u << s; }
constexpr bool bit(std::uint64_t n, unsigned s) { return (n & (std::uint64_t(1) << s)) != 0; }
constexpr unsigned field(std::uint64_t n, unsigned width, unsigned s) {
    return unsigned((n >> (width * s)) & ((std::uint64_t(1) << width) - 1));
}
constexpr std::uint64_t put(std::uint64_t n, unsigned width, unsigned s, unsigned value) {
    const unsigned shift = width * s;
    const auto mask = ((std::uint64_t(1) << width) - 1) << shift;
    return (n & ~mask) | ((std::uint64_t(value) << shift) & mask);
}
constexpr unsigned physical(Addr address) { return unsigned(address >> 6); }
constexpr unsigned lane(Addr address) { return physical(address) & 3; }
constexpr unsigned local(Addr address) { return physical(address) >> 2; }
constexpr Addr word(unsigned k) { return base[k / 2] + 64 * (k % 2); }
constexpr Addr scalar_addr(unsigned s) { return base[s] + 0x48; }
static_assert(lane(word(0)) == 0 && lane(word(1)) == 1 && lane(word(2)) == 2 && lane(word(3)) == 3);
enum class Mode { Mounted, UpperBMediaError, WrongFirst };
enum Command { Act, Pre, Rd, Wr, Ref };

struct Slot {
    unsigned arm_count = 0, w_count = 0, aw_count = 0, b_count = 0;
    unsigned capture_count = 0, req_count = 0, rsp_count = 0, clean_pay = 0;
    unsigned loan_count = 0, release_take = 0, release_count = 0;
    unsigned loan_hold = 0, b_hold = 0, scalar_b = 0, scalar_hold = 0, read_count = 0;
    unsigned armed_epoch = 0, mask = 0, status = pending;
    bool active = false, b_paid = false, borrowed = false, releasing = false;
    unsigned prefix() const { return 64 * ((mask == 3) ? 2 : mask == 1 ? 1 : 0); }
    bool ready_record() const { return active && b_paid && mask == 3 && status == prepared; }
};
struct Ticket {
    Addr addr = 0;
    Beat bytes{};
    Code code{}, snapshot{};
    bool enabled = false, is_write = false, fail = false, release = true;
    bool ingress = false, captured = false, routed = false, admitted = false;
    bool native = false, physical_paid = false, native_paid = false, guard_paid = false;
    bool writer_paid = false;
    unsigned client = 0, guard_tag = 0, native_tag = 0, capture_cycle = 0;
    unsigned due = 0, w_cycle = 0, guard_cycle = 0, physical_hold = 0;
    std::optional<unsigned> token;
    bool held() const { return token.has_value() && !physical_paid && !release; }
};
struct Reader {
    unsigned slot, id, cursor = 0;
    bool accepted = false;
};
struct Scalar {
    unsigned slot, id, tag = 0;
    Beat data{};
    bool aw = false, w = false, ingress = false, denied = false, paid = false;
};
struct HeldB { unsigned slot, id, status; };

class Bench {
    Dut d;
    const Mode mode;
    std::array<Slot, 2> slots{};
    std::array<Ticket, 8> tickets{}; // Four real WRITEs, then four separately requested READs.
    std::array<Code, 4> cold{}, memory{};
    std::array<std::array<std::optional<unsigned>, 8>, 4> open_rows{};
    std::array<unsigned, 4> flights{none, none, none, none}, refs{};
    std::optional<unsigned> offered_aw, live_aw;
    std::optional<Reader> reader;
    std::optional<Scalar> scalar;
    std::optional<HeldB> held_b;
    unsigned cycle = 0, checks = 0, mounts = 0, aw_hold = 0, overlap_wait = 0;
    unsigned phy_reads = 0, phy_writes = 0, phy_errors = 0, phy_write_paid = 0;
    unsigned peer_release = 0, failed_peer_release = 0, park_hold = 0, span_denials = 0;
    unsigned read_while_b_held = 0, simultaneous_arm = 0, b_loan_a_live = 0;
    const char* phase = "reset";

    bool failed() const { return mode == Mode::UpperBMediaError; }
    bool cold_mode() const { return mode == Mode::WrongFirst; }
    void need(bool ok, const char* why) {
        ++checks;
        if (!ok)
            throw std::runtime_error("cycle=" + std::to_string(cycle) + " phase=" + phase + ": " + why);
    }
    template<class Condition>
    void until(Condition condition, const char* why) {
        for (unsigned i = 0; i < 900; ++i) {
            d.eval();
            if (condition()) return;
            tick();
        }
        need(false, why);
    }
    void step(unsigned n) { while (n--) tick(); }

    void check_policy() {
        need(d.fill_pair_configuration_ok, "four fixed allocations were not legal");
        need(!d.fill_common_protocol_fault && !d.fill_protocol_fault && !d.exchange_filter_protocol_fault
                 && !d.axi_write_protocol_fault && !d.axi_read_protocol_fault && !d.scalar_protocol_fault
                 && !d.guard_protocol_fault && !d.lane_guard_protocol_fault && !d.router_protocol_fault
                 && !d.phy_protocol_fault && !d.refresh_overdue && !d.patrol_protocol_fault
                 && !d.span_protocol_fault && !d.axi_read_corrected_pulse && !d.axi_rmw_corrected_pulse
                 && !d.scalar_guard_read_corrected_pulse && !d.scalar_guard_write_corrected_pulse,
             "unexpected RTL transport or correction diagnostic");
        need(d.storage_format == rs_format && bool(d.media_open) == (mounts && !cold_mode())
                 && bool(d.media_format_fault) == (mounts && cold_mode()),
             "first real format declaration did not govern native memory");
        need(bool(d.bulk_aw_active) == bool(live_aw)
                 && d.bulk_aw_window == (live_aw ? pick(*live_aw) : 0),
             "accepted serial AW owner changed before its own original B payment");
        need(!d.span_take && !d.span_rsp_valid && !d.span_busy && !d.child_run_valid
                 && !d.scrub_req_valid && !d.scrub_rsp_valid,
             "unrequested or refused patrol acquired an actual reservation");
        if (d.span_run_valid) {
            need(!d.span_run_ready && !d.span_pool_disjoint, "actual overlapping offered span escaped the pool gate");
            ++span_denials;
        }
        if (!d.media_open)
            need(!d.writer_aw_take && !d.writer_w_take && !d.pair_ar_take && !d.fill_arm_ready
                     && !d.fill_bind_ready && !d.loan_release_ready && !d.loan_valid && !d.s_bvalid
                     && !d.s_rvalid && !d.s64_bvalid,
                 "closed transport admitted an original host or owner edge");

        for (unsigned s = 0; s < slots.size(); ++s) {
            const auto& x = slots[s];
            const bool parked = x.b_paid && x.status == media;
            need(field(d.fill_source_write_paid_mask, 2, s) == x.mask
                     && field(d.fill_source_paid_prefix_bytes, 8, s) == x.prefix()
                     && bit(d.fill_source_write_paid, s) == (x.mask == 3)
                     && bit(d.fill_source_b_paid, s) == x.b_paid
                     && bit(d.fill_source_prepared, s) == x.ready_record()
                     && field(d.fill_status, 4, s) == x.status && bit(d.fill_quarantined, s) == parked,
                 "a slot spent its peer's B or unqualified or wrong-phase media credit");
            need(bit(d.fill_lease_active, s) == x.active
                     && field(d.fill_lease_epoch, 32, s) == (x.active ? x.armed_epoch : 0),
                 "a slot lost or inherited another epoch's resident ownership");
            if (bit(d.loan_valid, s)) {
                need(x.ready_record() && !x.borrowed && !x.releasing && bit(d.fill_bind_valid, s)
                         && field(d.fill_bind_epoch, 32, s) == x.armed_epoch
                         && field(d.loan_epoch, 32, s) == x.armed_epoch
                         && field(d.loan_source_base, 32, s) == base[s]
                         && field(d.loan_source_end, 32, s) == base[s] + 128
                         && bit(d.fill_bind_ready, s) == bit(d.loan_ready, s),
                     "loan changed its exact resident range/epoch or preceded its paid original B");
                if (!bit(d.loan_ready, s)) ++slots[s].loan_hold;
            } else {
                need(!bit(d.fill_bind_ready & d.fill_bind_valid, s),
                     "consumer accepted a selected bind with no actual loan");
                need(!(x.ready_record() && !x.borrowed && !x.releasing && bit(d.fill_bind_valid, s)),
                     "a healthy held exact requester lost its own loan VALID");
            }
        }
        for (unsigned k = 0; k < 4; ++k) if (tickets[k].held()) {
            const auto s = k / 2;
            need(live_aw == s && !d.s_bvalid && !bit(d.loan_valid, s)
                     && slots[s].mask == k % 2 && memory[k] == cold[k],
                 "actual lower or upper physical debt prematurely changed backing, B or loan");
            ++tickets[k].physical_hold;
            if (s == 1 && bit(d.loan_valid, 0) && !bit(d.loan_ready, 0)) ++overlap_wait;
        }
    }

    void sample_original_requests(unsigned arms, unsigned loans, unsigned releases) {
        if (d.format_take) {
            need(!mounts && !d.media_open && d.media_format_valid
                     && d.media_format == (cold_mode() ? 0u : rs_format),
                 "format accepted a different first native declaration");
            ++mounts;
        }
        if (arms == 3) ++simultaneous_arm;
        for (unsigned s = 0; s < slots.size(); ++s) {
            auto& x = slots[s];
            if (bit(arms, s)) {
                const bool first = x.arm_count == 0;
                need(d.media_open && !x.active && field(d.fill_arm_awid, 8, s) == bulk_id
                         && field(d.fill_arm_epoch, 32, s) == (first ? epoch[s] : next_a_epoch)
                         && (first || (s == 0 && !failed() && x.release_count == 1
                                             && slots[1].release_count == 1 && x.arm_count == 1)),
                     "trusted arm spent another slot's checkpoint or stale epoch");
                ++x.arm_count;
                x.armed_epoch = first ? epoch[s] : next_a_epoch;
                x.active = true;
            }
            if (bit(loans, s)) {
                need(x.ready_record() && !x.borrowed && !x.loan_count && bit(d.fill_bind_ready & d.fill_bind_valid, s),
                     "actual loan acceptance did not match the owned bind");
                if (s == 1 && slots[0].borrowed && !slots[0].releasing) ++b_loan_a_live;
                x.borrowed = true;
                ++x.loan_count;
            }
            if (bit(releases, s)) {
                need(x.borrowed && !x.releasing && !x.release_take
                         && field(d.loan_release_epoch, 32, s) == x.armed_epoch
                         && !bit(d.fill_release_fire, s),
                     "release acceptance skipped the distinct checked release edge");
                x.releasing = true;
                ++x.release_take;
            }
            if (bit(d.fill_release_fire, s)) {
                need(x.borrowed && x.releasing && x.active && x.release_take == 1 && !x.release_count
                         && !bit(releases, s) && field(d.fill_lease_epoch, 32, s) == x.armed_epoch,
                     "registered release had no preceding exact resident epoch");
                if (s == 1 && slots[0].borrowed && !slots[0].releasing) ++peer_release;
                if (s == 0 && slots[1].active && slots[1].b_paid && slots[1].status == media)
                    ++failed_peer_release;
                ++x.release_count;
                x.active = x.b_paid = x.borrowed = x.releasing = false;
                x.mask = 0;
                x.status = pending;
            }
        }
        const bool aw = d.s_awvalid && d.s_awready;
        const bool w = d.s_wvalid && d.s_wready;
        const bool b = d.s_bvalid && d.s_bready;
        need(bool(d.lease_aw_fire) == aw && bool(d.writer_aw_take) == aw
                 && bool(d.lease_w_fire) == w && bool(d.writer_w_take) == w
                 && bool(d.lease_b_fire) == b
                 && d.slot_aw_fire == (aw && offered_aw ? pick(*offered_aw) : 0)
                 && d.slot_w_fire == (w && live_aw ? pick(*live_aw) : 0)
                 && d.slot_b_fire == (b && live_aw ? pick(*live_aw) : 0),
             "observer or per-slot event does not match original serial AW/W/B");
        if (aw) {
            need(offered_aw.has_value() && !live_aw && !w && !b,
                 "new original AW turned before the older transaction's true B");
            const unsigned s = *offered_aw;
            auto& x = slots[s];
            need(x.active && x.arm_count == 1 && !x.aw_count && d.s_awaddr == base[s]
                     && d.s_awid == bulk_id && d.s_awlen == 1 && d.s_awsize == 6
                     && d.s_awburst == 1 && !d.s_awlock,
                 "wrong full source address, geometry, numeric ID or prior arm on real AW");
            ++x.aw_count;
            live_aw = offered_aw;
            offered_aw.reset();
        }
        if (w) {
            need(live_aw.has_value() && !aw && !b, "actual W had no saved original address owner");
            const unsigned s = *live_aw;
            auto& x = slots[s];
            need(x.w_count < 2, "extra actual W for the same original AW");
            auto& t = tickets[2 * s + x.w_count];
            need(d.s_wstrb == full && bool(d.s_wlast) == (x.w_count == 1)
                     && unpack<64>(d.s_wdata) == t.bytes
                     && (x.w_count == 0 || (x.mask == 1 && tickets[2 * s].writer_paid)),
                 "upper W advanced before true lower payment or lost original data/strobes");
            t.w_cycle = cycle;
            ++x.w_count;
        }
        const bool ar = d.s_arvalid && d.s_arready;
        need(bool(d.pair_ar_take) == ar, "readback observer differed from actual public AR");
        if (ar) {
            need(reader && !reader->accepted && d.s_arid == reader->id
                     && d.s_araddr == base[reader->slot] && d.s_arlen == 1
                     && d.s_arsize == 6 && d.s_arburst == 1 && !d.s_arlock,
                 "unexpected true guarded AR or wrong readback extent");
            reader->accepted = true;
        }
        need(bool(d.scalar_aw_take) == bool(d.s64_awvalid && d.s64_awready)
                 && bool(d.scalar_w_take) == bool(d.s64_wvalid && d.s64_wready),
             "scalar observations did not track accepted original AW/W");
        if (d.scalar_aw_take) {
            need(scalar && !scalar->aw && d.s64_awaddr == scalar_addr(scalar->slot)
                     && d.s64_awid == scalar->id && d.s64_awlen == 0 && d.s64_awsize == 3
                     && d.s64_awburst == 1 && !d.s64_awlock,
                 "actual scalar AW was not the requested in-pool word");
            scalar->aw = true;
        }
        if (d.scalar_w_take) {
            need(scalar && !scalar->w && d.s64_wlast && d.s64_wstrb == 0xff00
                     && unpack<64>(d.s64_wdata) == scalar->data,
                 "actual scalar W lost original data/strobes");
            scalar->w = true;
        }
    }

    Ticket& current_write() {
        need(live_aw.has_value(), "protected WRITE without accepted original AW");
        const unsigned s = *live_aw;
        const auto count = slots[s].w_count;
        need(count > 0 && count <= 2, "protected WRITE without preceding real W");
        auto& t = tickets[2 * s + count - 1];
        need(cycle > t.w_cycle, "observed permit did not follow an earlier accepted public W");
        return t;
    }
    void sample_filter_ingress() {
        need((d.exchange_fill_capture & 12) == 0 && (d.exchange_deny_capture & 3) == 0,
             "bulk fill denied or scalar path gained a fill permit");
        if (d.lease_permit_source_fill) {
            auto& t = current_write();
            const auto s = *live_aw;
            need(d.lease_permit_source_fill == pick(s)
                     && field(d.lease_permit_source_beat, 26, s) == physical(t.addr)
                     && !t.captured,
                 "fill permission came from a stale or peer AW instead of current W");
        }
        if (bit(d.exchange_req_fire, 0)) {
            auto& t = current_write();
            need(!t.ingress && d.exchange_req_op[0] == write && d.exchange_req_beat[0] == physical(t.addr)
                     && d.exchange_req_strobe[0] == full && unpack<64>(d.exchange_req_data[0]) == t.bytes,
                 "first escrow did not receive the immutable accepted writer tuple");
            t.ingress = true;
            t.guard_tag = d.exchange_req_tag[0];
        }
        if (d.exchange_fill_capture & 3) {
            auto& t = current_write();
            const auto s = *live_aw;
            need((d.exchange_fill_capture & 3) == pick(s) && bit(d.lease_permit_source_fill, s)
                     && t.ingress && !t.captured && d.exchange_stage_beat[0][s] == physical(t.addr)
                     && d.exchange_stage_tag[0][s] == t.guard_tag && d.exchange_stage_strobe[0][s] == full,
                 "active filtered capture had no exact W and per-slot permit");
            t.captured = true;
            t.capture_cycle = cycle;
            ++slots[s].capture_count;
        }
        if (bit(d.exchange_req_fire, 1)) {
            need(scalar && scalar->aw && scalar->w && !scalar->ingress && d.exchange_req_op[1] == write
                     && d.exchange_req_beat[1] == physical(scalar_addr(scalar->slot))
                     && d.exchange_req_strobe[1] == 0xff00 && unpack<64>(d.exchange_req_data[1]) == scalar->data,
                 "scalar ownership did not come from its original accepted word");
            scalar->ingress = true;
            scalar->tag = d.exchange_req_tag[1];
        }
        if (d.exchange_deny_capture & 12) {
            need(scalar && scalar->ingress && !scalar->denied
                     && d.exchange_deny_capture == pick(2 + scalar->slot)
                     && d.exchange_stage_beat[1][scalar->slot] == physical(scalar_addr(scalar->slot))
                     && d.exchange_stage_tag[1][scalar->slot] == scalar->tag
                     && d.exchange_stage_strobe[1][scalar->slot] == 0xff00,
                 "wrong filter stage claimed the actual refused scalar word");
            scalar->denied = true;
        }
    }

    void check_foreground() {
        need(!bit(d.bridge_req_valid | d.bridge_rsp_valid, 3),
             "protected scalar denial leaked to the actual media guard client");
        const bool req = bit(d.bridge_req_fire, 0), rsp = bit(d.bridge_rsp_fire, 0);
        need(bool(d.lease_fill_req_fire) == req && bool(d.lease_fill_rsp_fire) == rsp
                 && d.slot_guard_req_fire == (req && live_aw ? pick(*live_aw) : 0)
                 && d.slot_guard_rsp_fire == (rsp && live_aw ? pick(*live_aw) : 0),
             "slot paid an intermediate filter edge or its peer's final guard credit");
        for (unsigned c = 0; c < 3; ++c) {
            if (bit(d.bridge_req_valid, c)) {
                const Addr addr = Addr(d.bridge_req_beat[c]) << 6;
                unsigned k = none;
                for (unsigned j = 0; j < tickets.size(); ++j) {
                    const auto& t = tickets[j];
                    if (t.enabled && !t.routed && t.addr == addr && t.is_write == (c == 0)) {
                        need(k == none, "ambiguous foreground request on actual guard");
                        k = j;
                    }
                }
                need(k != none, "guard accepted demand outside an expected actual AW or AR");
                auto& t = tickets[k];
                need(d.bridge_req_op[c] == (t.is_write ? write : read)
                         && d.bridge_req_strobe[c] == (t.is_write ? full : 0)
                         && unpack<64>(d.bridge_req_data[c]) == (t.is_write ? t.bytes : Beat{}),
                     "final routed guard offer changed the whole byte beat, op, or strobe");
                if (t.is_write)
                    need(&current_write() == &t && t.captured && cycle > t.capture_cycle
                             && d.bridge_req_tag[c] == t.guard_tag,
                         "final c0 accepted an unowned or unqualified filtered WRITE");
                else
                    need(reader && reader->accepted && k / 2 - 2 == reader->slot,
                         "actual guarded READ escaped its independently accepted original AR");
                if (bit(d.bridge_req_fire, c)) {
                    t.routed = true;
                    t.client = c;
                    t.guard_tag = d.bridge_req_tag[c];
                    if (t.is_write) ++slots[k / 2].req_count;
                }
            }
            if (bit(d.bridge_rsp_fire, c)) {
                unsigned k = none;
                for (unsigned j = 0; j < tickets.size(); ++j) {
                    const auto& t = tickets[j];
                    if (t.routed && t.native_paid && !t.guard_paid && t.client == c
                            && t.guard_tag == d.bridge_rsp_tag[c]) {
                        need(k == none, "ambiguous final guard receipt on owned port");
                        k = j;
                    }
                }
                need(k != none, "actual guard receipt had no exact prior native paid slot");
                auto& t = tickets[k];
                need(d.bridge_rsp_op[c] == (t.is_write ? write : read) && !bit(d.bridge_rsp_corrected, c)
                         && bit(d.bridge_rsp_error, c) == t.fail
                         && unpack<64>(d.bridge_rsp_data[c]) == (t.is_write ? Beat{} : t.bytes),
                     "final client receipt lost owned WRITE/READ status or data");
                t.guard_paid = true;
                t.guard_cycle = cycle;
                if (t.is_write) {
                    need(&current_write() == &t, "real final WRITE receipt paid a different slot");
                    auto& x = slots[k / 2];
                    ++x.rsp_count;
                    if (t.fail) x.status = media;
                    else {
                        x.mask |= pick(k % 2);
                        ++x.clean_pay;
                    }
                }
            }
        }
        // Both escrows forward a matching owed terminal combinationally;
        // the original writer and final c0 pay together, not on an intermediate acknowledgement.
        need(bit(d.exchange_rsp_fire, 0) == rsp,
             "original writer paid on an intermediate filter response, not actual c0");
        if (bit(d.exchange_rsp_fire, 0)) {
            auto& t = current_write();
            need(t.guard_paid && cycle == t.guard_cycle && !t.writer_paid
                     && d.exchange_rsp_tag[0] == t.guard_tag && d.exchange_rsp_op[0] == write
                     && bit(d.exchange_rsp_error, 0) == t.fail && !bit(d.exchange_rsp_corrected, 0)
                     && unpack<64>(d.exchange_rsp_data[0]) == Beat{},
                 "original writer terminal was early or lost exact final c0 identity and status");
            t.writer_paid = true;
        }
        if (bit(d.exchange_rsp_fire, 1)) {
            need(scalar && scalar->denied && !scalar->paid && d.scalar_guard_terminal
                     && d.exchange_rsp_tag[1] == scalar->tag && d.exchange_rsp_op[1] == write
                     && bit(d.exchange_rsp_error, 1) && !bit(d.exchange_rsp_corrected, 1)
                     && unpack<64>(d.exchange_rsp_data[1]) == Beat{},
                 "original scalar writer lost its actual local denial receipt");
            scalar->paid = true;
        }
    }

    void check_stripes() {
        for (unsigned l = 0; l < flights.size(); ++l) {
            const unsigned fired = d.lane_guard_fire[l];
            need(!(fired & (fired - 1)), "one lane admitted multiple native guard owners");
            for (unsigned c = 0; c < 8; ++c) if (bit(fired, c)) {
                unsigned k = none;
                for (unsigned j = 0; j < tickets.size(); ++j) {
                    const auto& t = tickets[j];
                    if (t.routed && !t.admitted && t.client == c && lane(t.addr) == l
                            && local(t.addr) == d.lane_guard_beat[l][c] && t.guard_tag == d.lane_guard_tag[l][c]) {
                        need(k == none, "ambiguous lane guard identity");
                        k = j;
                    }
                }
                need(k != none && d.lane_guard_op[l][c] == (tickets[k].is_write ? write : read),
                     "lane admission changed real striped guard identity or direction");
                tickets[k].admitted = true;
            }
            if (bit(d.lane_native_req_valid, l)) {
                unsigned k = none;
                for (unsigned j = 0; j < tickets.size(); ++j) {
                    const auto& t = tickets[j];
                    if (t.admitted && !t.native && lane(t.addr) == l
                            && local(t.addr) == d.lane_native_req_beat[l]
                            && t.is_write == bit(d.lane_native_req_write, l)) {
                        need(k == none, "ambiguous native controller owner");
                        k = j;
                    }
                }
                need(k != none, "native data request had no actual admitted striped owner");
                auto& t = tickets[k];
                need(unpack<64>(d.lane_native_req_data[l]) == (t.is_write ? t.bytes : Beat{}),
                     "actual native controller offer changed the guarded payload");
                if (bit(d.lane_native_req_ready, l)) {
                    need(flights[l] == none, "second native data ticket overrode a real lane debt");
                    t.native = true;
                    t.native_tag = d.lane_native_req_tag[l];
                    flights[l] = k;
                }
            }
            if (bit(d.lane_native_rsp_valid, l)) {
                const auto k = flights[l];
                need(k != none, "native result lacked a real accepted original request");
                auto& t = tickets[k];
                need(t.physical_paid && !t.native_paid && t.native_tag == d.lane_native_rsp_tag[l]
                         && t.is_write == bit(d.lane_native_rsp_write, l)
                         && t.fail == bit(d.lane_native_rsp_error, l) && !bit(d.lane_native_rsp_corrected, l)
                         && unpack<64>(d.lane_native_rsp_data[l]) == (t.is_write ? Beat{} : t.bytes),
                     "native return lost previously accepted exact physical token/data/direction/status");
                if (bit(d.lane_native_rsp_ready, l)) {
                    t.native_paid = true;
                    flights[l] = none;
                }
            }
        }
    }
    void drive_phy() {
        d.phy_cmd_ready = 15;
        d.phy_cpl_valid = d.phy_cpl_write = d.phy_cpl_error = 0;
        for (unsigned l = 0; l < flights.size(); ++l) if (flights[l] != none) {
            const auto& t = tickets[flights[l]];
            if (!t.token || t.physical_paid || !t.release || cycle < t.due) continue;
            d.phy_cpl_valid |= pick(l);
            if (t.is_write) d.phy_cpl_write |= pick(l);
            if (t.fail) d.phy_cpl_error |= pick(l);
            d.phy_cpl_token[l] = *t.token;
            pack(d.phy_cpl_rcode[l], t.is_write ? Code{} : t.snapshot);
        }
    }
    void check_phy() {
        for (unsigned l = 0; l < flights.size(); ++l) {
            if (bit(d.phy_cmd_valid & d.phy_cmd_ready, l)) {
                const unsigned op = d.phy_cmd_op[l], bank = d.phy_cmd_bank[l];
                const unsigned row = d.phy_cmd_row[l], col = d.phy_cmd_col[l];
                const auto cw = unpack<72>(d.phy_cmd_wcode[l]);
                need(bank < 8 && op <= Ref, "unknown physical command or bank");
                auto& opened = open_rows[l][bank];
                if (!d.media_open) need(op == Ref, "closed format issued demand on a real PHY lane");
                if (op == Wr || op == Rd) {
                    const auto k = flights[l];
                    need(k != none, "actual PHY data command lacked a native admission");
                    auto& t = tickets[k];
                    need(!t.token && opened && *opened == row && lane(t.addr) == l
                             && local(t.addr) == ((row * 8) + bank) * 64 + col
                             && op == (t.is_write ? Wr : Rd) && cw == (t.is_write ? t.code : Code{}),
                         "actual PHY used the wrong open address/stripe/op/full RS codeword");
                    t.token = d.phy_cmd_token[l];
                    t.due = cycle + 4;
                    t.snapshot = t.is_write ? cw : memory[k % 4];
                    if (t.is_write) ++phy_writes;
                    else {
                        need(t.snapshot == t.code, "guarded readback saw wrong modeled original or committed byte/coding");
                        ++phy_reads;
                    }
                } else {
                    need(d.phy_cmd_token[l] == 0 && cw == Code{}, "nondata command carried a fake token/codeword");
                    if (op == Act) {
                        need(!opened, "physical activate had a still-open bank");
                        opened = row;
                    } else if (op == Pre) {
                        need(opened.has_value(), "physical precharge addressed a closed bank");
                        opened.reset();
                    } else {
                        need(!opened, "physical per-bank REF targeted an open bank");
                        ++refs[l];
                    }
                }
            }
            if (bit(d.phy_cpl_valid, l)) {
                const auto k = flights[l];
                need(k != none, "modeled PHY completion had no actual lane data command");
                auto& t = tickets[k];
                need(t.token && !t.physical_paid && t.release && cycle >= t.due
                         && *t.token == d.phy_cpl_token[l] && t.is_write == bit(d.phy_cpl_write, l)
                         && t.fail == bit(d.phy_cpl_error, l)
                         && unpack<72>(d.phy_cpl_rcode[l]) == (t.is_write ? Code{} : t.snapshot),
                     "modeled result changed genuine accepted physical identity, bytes, or minimum delay");
                if (bit(d.phy_cpl_ready, l)) {
                    if (t.is_write && !t.fail) {
                        memory[k] = t.snapshot;
                        ++phy_write_paid;
                    }
                    if (t.fail) {
                        need(failed() && k == 3 && l == 3 && t.is_write && memory[k] == cold[k],
                             "media error did not pay exactly the real matching upper-B WRITE token");
                        ++phy_errors;
                    }
                    t.physical_paid = true;
                }
            }
        }
    }

    void sample_original_returns() {
        if (d.s_bvalid) {
            need(live_aw && slots[*live_aw].w_count == 2 && !slots[*live_aw].b_paid,
                 "actual original B had no unresolved exact serial AW/W");
            const auto s = *live_aw;
            auto& x = slots[s];
            const bool bad = failed() && s == 1;
            const unsigned bstatus = bad ? slverr : okay;
            need(d.s_bid == bulk_id && d.s_bresp == bstatus && x.mask == (bad ? 1u : 3u)
                     && tickets[2 * s].writer_paid && tickets[2 * s + 1].writer_paid
                     && !bit(d.loan_valid, s) && !bit(d.fill_source_prepared, s),
                 "B appeared before both true final WRITE results or presented wrong original response");
            if (held_b)
                need(held_b->slot == s && held_b->id == d.s_bid && held_b->status == d.s_bresp,
                     "held original B did not retain its owner, ID and response");
            if (d.s_bready) {
                held_b.reset();
                live_aw.reset();
                x.b_paid = true;
                x.status = bad ? media : prepared;
                ++x.b_count;
            } else {
                held_b = HeldB{s, unsigned(d.s_bid), unsigned(d.s_bresp)};
                ++x.b_hold;
                if (s == 0 && offered_aw == 1u) {
                    need(d.s_awvalid && !d.s_awready && d.s_awaddr == base[1] && d.s_awid == bulk_id
                             && !d.slot_aw_fire && !slots[1].aw_count && !slots[1].mask && !slots[1].b_paid,
                         "prospective equal-ID B-side AW borrowed older held B before its actual acceptance");
                    ++aw_hold;
                }
            }
        } else need(!held_b, "unaccepted original B was withdrawn");
        if (d.s_rvalid) {
            need(reader && reader->accepted && reader->cursor < 2, "actual readback had no older accepted AR");
            const auto s = reader->slot;
            const unsigned k = 4 + 2 * s + reader->cursor;
            const auto& t = tickets[k];
            need(t.guard_paid && cycle > t.guard_cycle && d.s_rid == reader->id && d.s_rresp == okay
                     && bool(d.s_rlast) == (reader->cursor == 1) && unpack<64>(d.s_rdata) == t.bytes,
                 "real original guarded R lost same-beat original data, ID, status or RLAST");
            need(live_aw == 1 && d.s_bvalid && !d.s_bready && slots[0].borrowed,
                 "true readback missed the simultaneously retained A lease and held original B response");
            if (d.s_rready) {
                ++reader->cursor;
                ++slots[s].read_count;
                ++read_while_b_held;
            }
        }
        if (d.s64_bvalid) {
            need(scalar && scalar->paid && d.s64_bid == scalar->id && d.s64_bresp == slverr
                     && tickets[2].held() && slots[0].borrowed && !slots[scalar->slot].scalar_b,
                 "actual original scalar SLVERR was duplicated, not local or outlived the held B lower debt");
            if (d.s64_bready) ++slots[scalar->slot].scalar_b;
            else ++slots[scalar->slot].scalar_hold;
        }
        need(!d.s64_rvalid, "unrequested scalar read returned data");
    }

    void tick() {
        need(cycle < 5200, "exceeded independent finite fixture bound");
        d.clk = 0;
        drive_phy();
        d.eval();
        check_policy();
        const unsigned arms = d.fill_arm_valid & d.fill_arm_ready;
        const unsigned loans = d.loan_valid & d.loan_ready;
        const unsigned releases = d.loan_release_valid & d.loan_release_ready;
        const bool aw = d.writer_aw_take, w = d.writer_w_take, ar = d.pair_ar_take;
        const bool sa = d.scalar_aw_take, sw = d.scalar_w_take, fmt = d.format_take;
        sample_original_requests(arms, loans, releases);
        sample_filter_ingress();
        check_foreground();
        check_stripes();
        check_phy();
        sample_original_returns();
        d.clk = 1;
        d.eval();
        ++cycle;
        d.clk = 0;
        if (aw) d.s_awvalid = 0;
        if (w) d.s_wvalid = 0;
        if (ar) d.s_arvalid = 0;
        if (sa) d.s64_awvalid = 0;
        if (sw) d.s64_wvalid = 0;
        if (fmt) d.media_format_valid = 0;
        d.fill_arm_valid &= ~arms;
        d.fill_bind_valid &= ~loans;
        d.loan_release_valid &= ~releases;
        d.eval();
    }

    void init() {
        d.clk = 0;
        d.reset = 1;
        d.media_format_valid = d.media_format = 0;
        d.s_awvalid = d.s_wvalid = d.s_bready = d.s_arvalid = d.s_rready = 0;
        d.s_awaddr = d.s_araddr = d.s_awid = d.s_arid = d.s_awlen = d.s_arlen = 0;
        d.s_awsize = d.s_arsize = 6;
        d.s_awburst = d.s_arburst = 1;
        d.s_awlock = d.s_arlock = d.s_wlast = 0;
        d.s_wstrb = 0;
        pack(d.s_wdata, Beat{});
        d.s64_awvalid = d.s64_wvalid = d.s64_bready = d.s64_arvalid = d.s64_rready = 0;
        d.s64_awaddr = d.s64_araddr = d.s64_awid = d.s64_arid = d.s64_awlen = d.s64_arlen = 0;
        d.s64_awsize = d.s64_arsize = 3;
        d.s64_awburst = d.s64_arburst = 1;
        d.s64_awlock = d.s64_arlock = d.s64_wlast = 0;
        d.s64_wstrb = 0;
        pack(d.s64_wdata, Beat{});
        d.fill_arm_valid = d.fill_bind_valid = d.loan_ready = d.loan_release_valid = 0;
        d.fill_arm_epoch = d.fill_bind_epoch = d.loan_release_epoch = 0;
        d.fill_arm_awid = 0;
        d.foreground_busy_hint = d.span_run_valid = d.span_rsp_ready = 0;
        d.span_run_start_addr = d.span_run_end_addr = 0;
        d.span_run_tag = d.span_run_max_attempts = d.span_run_max_lane_cycles = d.span_run_gap_cycles = 0;
        d.phy_cmd_ready = d.phy_cpl_valid = d.phy_cpl_write = d.phy_cpl_error = 0;
        for (unsigned l = 0; l < flights.size(); ++l) {
            d.phy_cpl_token[l] = 0;
            pack(d.phy_cpl_rcode[l], Code{});
        }
        for (unsigned i = 0; i < 4; ++i) {
            d.eval();
            d.clk = 1;
            d.eval();
            d.clk = 0;
        }
        d.reset = 0;
        d.eval();

        const std::array<Byte, 8> parity{0xa9, 0xdc, 0x83, 0xc2, 0x20, 0x87, 0x5d, 0x8b};
        Beat raw{};
        for (unsigned k = 0; k < raw.size(); ++k) raw[k] = Byte(k);
        const auto anchor_code = encode(raw);
        need(std::equal(parity.begin(), parity.end(), anchor_code.begin() + raw.size()),
             "independent GF(256) codeword reference anchor disagrees");
        for (unsigned k = 0; k < cold.size(); ++k) {
            cold[k] = memory[k] = encode(pattern(0x27 + 19 * k));
            auto& t = tickets[k];
            t.addr = word(k);
            t.bytes = pattern(0x83 + 17 * k);
            t.code = encode(t.bytes);
            t.enabled = t.is_write = true;
            t.release = false;
            t.fail = failed() && k == 3;
            need(t.code != cold[k], "selected source READ preimage aliases distinct WRITE payload");
            for (unsigned j = 0; j < k; ++j)
                need(cold[k] != cold[j] && t.code != tickets[j].code, "physical stripes lacked distinct data witnesses");
        }
    }

    void arm_pair() {
        d.fill_arm_epoch = put(put(0, 32, 0, epoch[0]), 32, 1, epoch[1]);
        d.fill_arm_awid = put(put(0, 8, 0, bulk_id), 8, 1, bulk_id);
        d.fill_arm_valid = 3;
    }
    void offer_bind_pair() {
        d.fill_bind_epoch = put(put(0, 32, 0, epoch[0]), 32, 1, epoch[1]);
        d.fill_bind_valid = 3;
    }
    void offer_aw(unsigned s) {
        need(!offered_aw && !d.s_awvalid && !slots[s].aw_count, "fixture replaced an outstanding AXI AW");
        offered_aw = s;
        d.s_awvalid = 1;
        d.s_awaddr = base[s];
        d.s_awid = bulk_id;
        d.s_awlen = 1;
    }
    void offer_w(unsigned k) {
        need(!d.s_wvalid, "fixture replaced an outstanding AXI W");
        d.s_wvalid = 1;
        d.s_wstrb = full;
        d.s_wlast = k % 2;
        pack(d.s_wdata, tickets[k].bytes);
    }
    void hold_lower(unsigned s) {
        auto& x = slots[s];
        offer_w(2 * s);
        until([&] { return x.w_count == 1; }, "real lower W did not accept");
        offer_w(2 * s + 1);
        until([&] { return tickets[2 * s].held(); }, "real lower WRITE never acquired a modeled PHY token");
        step(7);
        need(live_aw == s && x.w_count == 1 && d.s_wvalid && !d.s_wready && tickets[2 * s].held(),
             "prospective upper W was not actually held behind real lower WRITE debt");
    }
    void finish_writes(unsigned s) {
        auto& lower = tickets[2 * s];
        auto& upper = tickets[2 * s + 1];
        need(lower.held() && !upper.token, "wrong real lower-to-upper debt cut");
        lower.release = true;
        until([&] { return upper.held(); }, "upper WRITE never acquired its own matching physical token");
        need(lower.native_paid && lower.guard_paid && lower.writer_paid
                 && memory[2 * s] == lower.code && memory[2 * s + 1] == cold[2 * s + 1],
             "only the truly settled lower physical beat must be committed before upper return");
        step(9);
        upper.release = true;
        until([&] { return d.s_bvalid; }, "real original B did not follow paid final guard result");
    }
    void take_b(unsigned s) {
        need(live_aw == s && d.s_bvalid && !d.s_bready, "fixture tried to pay an unowned original B");
        d.s_bready = 1;
        until([&] { return slots[s].b_count == 1; }, "original AXI B did not really accept");
        d.s_bready = 0;
        d.eval();
        need(!d.bulk_aw_active && !d.bulk_aw_window && !d.s_bvalid,
             "paid original B did not end its sole selected AW");
    }
    void take_loan(unsigned s) {
        need(bit(d.loan_valid, s) && !bit(d.loan_ready, s), "no presently held real loan to accept");
        d.loan_ready |= pick(s);
        until([&] { return slots[s].borrowed; }, "original exact tagged bind did not take its loan");
        d.loan_ready &= ~pick(s);
        d.eval();
        need(bit(d.fill_lease_active, s) && !bit(d.loan_valid, s)
                 && field(d.fill_lease_epoch, 32, s) == epoch[s],
             "taking actual tagged loan failed to retain source ownership");
    }
    void release_slot(unsigned s) {
        auto& x = slots[s];
        need(x.borrowed && !x.release_take && !d.loan_release_valid,
             "fixture attempted release without prior owned loan");
        d.loan_release_epoch = put(d.loan_release_epoch, 32, s, x.armed_epoch + 1);
        d.eval();
        need(!bit(d.loan_release_ready, s) && !bit(d.fill_release_fire, s),
             "prospective wrong full epoch acquired clean release readiness");
        d.loan_release_epoch = put(d.loan_release_epoch, 32, s, x.armed_epoch);
        d.loan_release_valid = pick(s);
        until([&] { return x.release_count == 1 && !bit(d.fill_lease_active, s); },
              "real checked release did not settle original owner");
        need(x.release_take == 1 && !bit(d.fill_source_b_paid, s)
                 && field(d.fill_source_write_paid_mask, 2, s) == 0,
             "checked release did not independently clear that slot's credit");
    }
    void deny_scalar(unsigned s) {
        need(!scalar && !d.s64_awvalid && !d.s64_wvalid && !d.s64_bvalid && !d.s64_bready
                 && slots[0].borrowed && tickets[2].held(),
             "scalar fixture replaced an owner or missed the true peer physical debt");
        scalar = Scalar{s, 0x37u + s};
        scalar->data = pattern(0xdf + s);
        d.s64_awvalid = d.s64_wvalid = 1;
        d.s64_awid = scalar->id;
        d.s64_awaddr = scalar_addr(s);
        d.s64_wstrb = 0xff00;
        d.s64_wlast = 1;
        pack(d.s64_wdata, scalar->data);
        until([&] { return d.s64_bvalid; }, "local scalar refusal did not return real original B");
        step(4);
        need(d.s64_bvalid && scalar->paid && scalar->denied && tickets[2].held(),
             "scalar refusal was not genuinely held without touching either source");
        d.s64_bready = 1;
        until([&] { return slots[s].scalar_b == 1; }, "host did not accept own local scalar denial");
        d.s64_bready = 0;
        scalar.reset();
    }
    void read_back(unsigned s) {
        need(!reader && !d.s_arvalid && slots[0].borrowed && live_aw == 1u && d.s_bvalid && !d.s_bready,
             "attempted source readback outside resident A and held original B");
        for (unsigned k = 2 * s; k < 2 * s + 2; ++k) {
            auto& t = tickets[4 + k];
            t.enabled = true;
            t.addr = word(k);
            t.bytes = failed() && k == 3 ? pattern(0x27 + 19 * k) : tickets[k].bytes;
            t.code = encode(t.bytes);
        }
        reader = Reader{s, 0xa2u + s};
        d.s_arvalid = d.s_rready = 1;
        d.s_arid = reader->id;
        d.s_araddr = base[s];
        d.s_arlen = 1;
        until([&] { return reader->cursor == 2; }, "actual original two-beat guarded readback did not settle");
        d.s_rready = 0;
        reader.reset();
    }
    void hold_pool_overlap() {
        need(!d.span_run_valid, "fixture changed already offered span");
        d.span_run_tag = 0x36;
        d.span_run_max_attempts = 1;
        d.span_run_max_lane_cycles = 900;
        d.span_run_gap_cycles = 2;
        d.span_run_start_addr = 0x3100;
        d.span_run_end_addr = 0x3140;
        d.eval();
        need(d.span_pool_disjoint, "clean gap falsely touches a fixed reservation");
        for (Addr at : {Addr(0x3040), Addr(0x30c0), Addr(0x31c0), Addr(0x3240)}) {
            d.span_run_start_addr = at;
            d.span_run_end_addr = at + 64;
            d.eval();
            need(!d.span_pool_disjoint && !d.span_run_ready, "full protected range misclassified an upper-only prospective span");
        }
        d.span_run_start_addr = 0x30c0;
        d.span_run_end_addr = 0x3100;
        d.span_run_valid = 1; // Remains offered, not withdrawn or counted as a real span take.
        d.eval();
    }
    void arm_a_again() {
        need(!d.fill_arm_valid && slots[0].release_count == 1 && slots[1].release_count == 1,
             "fixture tried to rearm prior to both independent releases");
        d.fill_arm_epoch = put(d.fill_arm_epoch, 32, 0, epoch[0]);
        d.eval();
        need(!bit(d.fill_arm_ready, 0), "old A epoch regained prospective READY");
        d.fill_arm_epoch = put(d.fill_arm_epoch, 32, 0, next_a_epoch);
        d.fill_arm_valid = 1;
        until([&] { return slots[0].arm_count == 2; }, "newer A never accepted after checked release");
        step(3);
        need(d.fill_lease_active == 1 && field(d.fill_lease_epoch, 32, 0) == next_a_epoch
                 && !d.fill_source_write_paid_mask && !d.fill_source_b_paid && !d.fill_source_prepared && !d.loan_valid,
             "strictly newer A inherited B, prefix, loan or peer ownership");
    }
    void mounted() {
        phase = "first native format, equal-ID independent arms and bind offers";
        d.media_format_valid = 1;
        d.media_format = rs_format;
        until([&] { return d.media_open; }, "selected RS format did not really mount");
        arm_pair();
        offer_bind_pair();
        until([&] { return slots[0].arm_count == 1 && slots[1].arm_count == 1; },
              "independent full-epoch arms did not accept");
        phase = "actual two protected A WRITEs, original A B held against same-ID B AW";
        offer_aw(0);
        hold_lower(0);
        finish_writes(0);
        offer_aw(1);
        step(11);
        need(aw_hold >= 11 && live_aw == 0u && offered_aw == 1u && d.bulk_aw_window == 1
                 && !d.loan_valid && d.fill_source_write_paid_mask == 3,
             "held same-ID contender did not preserve older A ownership through original B");
        take_b(0);

        phase = "actual B lower PHY WR outstanding with A's original loan held and then paid";
        hold_lower(1);
        step(8);
        need(slots[0].loan_hold >= 8 && overlap_wait >= 8 && tickets[2].held() && d.loan_valid == 1,
             "A loan did not independently become visible during real B PHY debt");
        take_loan(0);
        hold_pool_overlap();
        if (!failed()) {
            phase = "actual scalar refusal on each upper source while A live and B lower debt held";
            deny_scalar(0);
            deny_scalar(1);
        }
        phase = "actual B upper PHY token and distinct original B response";
        finish_writes(1);
        step(9);
        need(d.s_bvalid && slots[0].borrowed && bit(d.fill_lease_active, 0) && !d.loan_valid,
             "peer writer disturbed existing A loan or exposed unaccepted B loan");
        read_back(0);
        read_back(1);
        take_b(1);

        if (!failed()) {
            phase = "hold and accept B loan, then independent B release before A";
            step(9);
            need(d.loan_valid == 2 && d.fill_lease_active == 3 && slots[0].borrowed,
                 "second full source could not become available with A retained");
            take_loan(1);
            release_slot(1);
            need(d.fill_lease_active == 1 && d.fill_source_b_paid == 1 && slots[0].borrowed,
                 "B checked release cleared or stole A's older resident ownership");
            phase = "only exact A release permits strictly later A epoch";
            release_slot(0);
            arm_a_again();
        } else {
            phase = "B media park holds exact prefix while existing A independently releases";
            d.loan_ready = 2; // B's real bind requester remains offered and wants any genuine receipt.
            d.fill_arm_epoch = put(d.fill_arm_epoch, 32, 1, epoch[1] + 1);
            d.fill_arm_valid = 2;
            for (unsigned i = 0; i < 10; ++i) {
                step(1);
                check_parked_b();
            }
            release_slot(0);
            for (unsigned i = 0; i < 12; ++i) {
                step(1);
                check_parked_b();
            }
            need(d.fill_lease_active == 2 && d.fill_source_b_paid == 2,
                 "release of A changed B's independently retained failed owner");
        }
        check_mounted_totals();
        report(failed() ? "upper_b_media_error" : "mounted");
    }
    void check_parked_b() {
        need(d.fill_quarantined == 2 && bit(d.fill_lease_active, 1)
                 && field(d.fill_lease_epoch, 32, 1) == epoch[1]
                 && field(d.fill_status, 4, 1) == media && bit(d.fill_source_b_paid, 1)
                 && field(d.fill_source_write_paid_mask, 2, 1) == 1
                 && field(d.fill_source_paid_prefix_bytes, 8, 1) == 64
                 && !bit(d.fill_source_prepared | d.fill_arm_ready | d.fill_bind_ready | d.loan_valid
                             | d.fill_release_fire | d.loan_release_ready, 1)
                 && bit(d.fill_bind_valid & d.loan_ready & d.fill_arm_valid, 1)
                 && memory[2] == tickets[2].code && memory[3] == cold[3],
             "true upper-B matched WRITE error changed exact prefix, quarantine or held requester");
        ++park_hold;
    }
    void check_mounted_totals() {
        const bool bad = failed();
        need(mounts == 1 && simultaneous_arm == 1 && slots[0].arm_count == (bad ? 1u : 2u)
                 && slots[1].arm_count == 1 && aw_hold >= 11 && overlap_wait >= 8
                 && phy_writes == 4 && phy_write_paid == (bad ? 3u : 4u) && phy_reads == 4
                 && phy_errors == unsigned(bad) && read_while_b_held == 4 && span_denials >= 9
                 && peer_release == unsigned(!bad) && failed_peer_release == unsigned(bad)
                 && b_loan_a_live == unsigned(!bad) && park_hold == (bad ? 22u : 0u)
                 && !live_aw && !offered_aw && !reader && !scalar && !held_b && d.exchange_filter_idle == 15,
             "end-to-end real owner isolation/counts or independently retired final pipelines changed");
        for (unsigned s = 0; s < slots.size(); ++s) {
            const auto& x = slots[s];
            const unsigned owns = bad && s == 1 ? 0 : 1;
            need(x.aw_count == 1 && x.w_count == 2 && x.b_count == 1 && x.capture_count == 2
                     && x.req_count == 2 && x.rsp_count == 2 && x.clean_pay == 1 + owns
                     && x.loan_count == owns && x.release_take == owns && x.release_count == owns
                     && x.b_hold >= 9 && (owns ? x.loan_hold >= 8 : x.loan_hold == 0)
                     && x.scalar_b == unsigned(!bad) && x.scalar_hold >= (bad ? 0u : 4u) && x.read_count == 2,
                 "slot lacked witnessed original edges, true credit, independent release or actual readback");
        }
        for (unsigned k = 0; k < tickets.size(); ++k) {
            const auto& t = tickets[k];
            need(t.enabled && t.routed && t.admitted && t.native && t.token && t.physical_paid
                     && t.native_paid && t.guard_paid
                     && (!t.is_write || (t.ingress && t.captured && t.writer_paid && t.physical_hold >= (k % 2 ? 9u : 7u))),
                 "enabled real guarded/physical ticket was lost or hold was not genuine");
        }
    }
    void wrong_first() {
        phase = "real wrong first mode with stable original AW/W/AR and both arm/bind offers";
        arm_pair();
        offer_bind_pair();
        d.loan_ready = 3;
        offer_aw(0);
        offer_w(0);
        d.s_arvalid = 1;
        d.s_araddr = base[1];
        d.s_arid = 0x91;
        d.s_rready = 1;
        d.media_format = 0;
        d.media_format_valid = 1;
        until([&] { return d.media_format_fault; }, "wrong first real format did not latch");
        step(63);
        need(mounts == 1 && offered_aw == 0u && !live_aw && d.s_awvalid && d.s_wvalid && d.s_arvalid
                 && d.fill_arm_valid == 3 && d.fill_bind_valid == 3 && !d.fill_lease_active
                 && !phy_reads && !phy_writes && !phy_errors && !phy_write_paid
                 && std::all_of(refs.begin(), refs.end(), [](unsigned n) { return n > 0; }),
             "cold rejection spent real demand or omitted autonomous REF on a physical lane");
        report("wrong_first");
    }
    void report(const char* label) const {
        const auto& a = slots[0];
        const auto& b = slots[1];
        std::cout << "PASS hbm3e_axi_banked_guarded_rs_span_u64_fill_pair_" << label
                  << " checks=" << checks << " cycles=" << cycle << " mounts=" << mounts
                  << " simultaneous_arm=" << simultaneous_arm << " arm_a=" << a.arm_count << " arm_b=" << b.arm_count
                  << " aw_a=" << a.aw_count << " aw_b=" << b.aw_count << " same_id_aw_hold=" << aw_hold
                  << " w_a=" << a.w_count << " w_b=" << b.w_count << " b_a=" << a.b_count << " b_b=" << b.b_count
                  << " b_hold_a=" << a.b_hold << " b_hold_b=" << b.b_hold
                  << " capture_a=" << a.capture_count << " capture_b=" << b.capture_count
                  << " c0_req_a=" << a.req_count << " c0_req_b=" << b.req_count
                  << " c0_rsp_a=" << a.rsp_count << " c0_rsp_b=" << b.rsp_count
                  << " clean_a=" << a.clean_pay << " clean_b=" << b.clean_pay
                  << " phy_hold_a0=" << tickets[0].physical_hold << " phy_hold_a1=" << tickets[1].physical_hold
                  << " phy_hold_b0=" << tickets[2].physical_hold << " phy_hold_b1=" << tickets[3].physical_hold
                  << " loan_a=" << a.loan_count << " loan_b=" << b.loan_count
                  << " loan_hold_a=" << a.loan_hold << " loan_hold_b=" << b.loan_hold
                  << " a_offer_during_b_lower=" << overlap_wait << " b_loan_with_a=" << b_loan_a_live
                  << " release_take_a=" << a.release_take << " release_take_b=" << b.release_take
                  << " release_a=" << a.release_count << " release_b=" << b.release_count
                  << " release_b_with_a=" << peer_release << " release_a_with_b_parked=" << failed_peer_release
                  << " parked_hold=" << park_hold << " b_mask=" << b.mask << " b_prefix=" << b.prefix()
                  << " scalar_b_a=" << a.scalar_b << " scalar_b_b=" << b.scalar_b << " span_denials=" << span_denials
                  << " read_while_b_held=" << read_while_b_held
                  << " phy_reads=" << phy_reads << " phy_writes=" << phy_writes
                  << " phy_write_paid=" << phy_write_paid << " phy_errors=" << phy_errors
                  << " ref0=" << refs[0] << " ref1=" << refs[1] << " ref2=" << refs[2] << " ref3=" << refs[3] << '\n';
    }
public:
    explicit Bench(Mode m) : mode(m) {}
    void run() {
        init();
        if (cold_mode()) wrong_first();
        else mounted();
        d.final();
    }
};
} // namespace

int main(int argc, char** argv) {
    try {
        Mode mode = Mode::Mounted;
        if (argc > 2) throw std::runtime_error("expected at most one run mode");
        if (argc == 2) {
            const std::string arg(argv[1]);
            if (arg == "--upper-b-media-error") mode = Mode::UpperBMediaError;
            else if (arg == "--wrong-first") mode = Mode::WrongFirst;
            else throw std::runtime_error("unknown run mode");
        }
        Verilated::commandArgs(argc, argv);
        Bench(mode).run();
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "FAIL hbm3e_axi_banked_guarded_rs_span_u64_fill_pair " << error.what() << '\n';
        return 1;
    }
}

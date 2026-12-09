// SPDX-License-Identifier: Apache-2.0
// Native pin ledger for one mounted P92 span plus its autonomous owner.
// PHY storage is only updated on a genuine matching accepted completion.
#include "Vtb_hbm3e_axi_banked_guarded_rs_autonomous_top.h"
#include <verilated.h>

#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {
using Addr = std::uint64_t;
using Byte = std::uint8_t;
using Beat = std::array<Byte, 64>;
using Code = std::array<Byte, 72>;
#include "p102_rs_codeword_ref.hpp"

constexpr unsigned lanes = 4, Y = 0, X = 1, Q = 3;
constexpr unsigned reader = 1, writer = 0, first_patrol = 2;
constexpr unsigned read_op = 0, write_op = 1, scrub_op = 2;
constexpr unsigned phy_read = 2, phy_write = 3, phy_ref = 4;
constexpr unsigned rs_format = 1, mask = 0xe, period = 17, quota = 3;
constexpr unsigned lane_cycles = 1200, gap = 2, media_error = 5, port_media_error = 4;
constexpr unsigned epoch0 = 0xa1500001, epoch1 = 0xa1500002;
constexpr std::array<Addr, lanes> address{0xa2136400, 0x80004040, 0x80004080, 0x800040c0};
constexpr Addr span_start = address[X], span_end = address[Q] + 64;
constexpr std::uint64_t full = ~std::uint64_t{0};
constexpr unsigned local(unsigned l) { return unsigned(address[l] >> 8); }
constexpr unsigned lane_byte(unsigned l) { return 64 * local(l); }
constexpr bool bit(unsigned v, unsigned n) { return (v >> n) & 1u; }
static_assert(local(X) == local(Q) && lane_byte(X) == 0x20001000 &&
              ((address[Y] >> 6) & 3) == Y && ((address[X] >> 6) & 3) == X &&
              ((address[2] >> 6) & 3) == 2 && ((address[Q] >> 6) & 3) == Q);

enum Kind { None, ScrubRead, RepairWrite, HostRead, HostWrite };
bool writing(Kind k) { return k == RepairWrite || k == HostWrite; }

struct LaneReceipt {
    unsigned status, next, attempted, clean, repaired, failed, failed_addr, port, elapsed;
    bool operator==(const LaneReceipt& r) const {
        return status == r.status && next == r.next && attempted == r.attempted &&
            clean == r.clean && repaired == r.repaired && failed == r.failed &&
            failed_addr == r.failed_addr && port == r.port && elapsed == r.elapsed;
    }
};
struct Lane {
    bool launched = false, reserved = false, escrow = false, guard = false;
    bool read_begin = false, read_done = false, write_begin = false, write_done = false;
    bool scrub_paid = false, received = false;
    unsigned tag = 0, escrow_at = 0;
    LaneReceipt receipt{};
};
struct Round {
    unsigned epoch = 0, index = 0, tag = 0, offer = 0, take = 0, pay = 0, hold = 0;
    unsigned launch = 0, receive = 0, first_report = 0, last_child = 0;
    std::array<Lane, lanes> lane{};
};
struct Flight {
    Kind kind = None;
    bool cas = false, paid = false, corrected = false, error = false;
    unsigned native_tag = 0, token = 0, due = 0;
    Code bytes{};
};
struct Host {
    bool live = false, booked = false, guard = false, started = false, native = false, lower = false;
    bool payload_paid = false, held = false;
    unsigned lane = 0, id = 0, tag = 0;
};

class Fixture {
    Vtb_hbm3e_axi_banked_guarded_rs_autonomous_top d;
    const bool media_case;
    unsigned checks = 0, cycle = 0, format = 0, arms = 0, stops = 0, runs = 0, reports = 0;
    unsigned origin = 0, accepted_epoch = 0, epoch_runs = 0, offered = 0, last_tag = 0;
    unsigned rd = 0, wr = 0, phy_terms = 0, native_terms = 0, guard_terms = 0;
    unsigned child_launched = 0, child_received = 0, scrub_accepted = 0;
    unsigned accepted_aw = 0, accepted_w = 0, paid_b = 0, accepted_ar = 0, paid_r = 0;
    unsigned overlap_b = 0, overlap_x = 0, held_r = 0, held_b = 0, repair_wait = 0;
    unsigned disable_at = 0, second_wait = 0, quiet_cycles = 0, first_error_at = 0;
    unsigned model_corrected = 0, model_error_reads = 0;
    bool allow_run = false, allow_repair = true, allow_second_read = true;
    const char* phase = "initialization";
    std::array<Round, 2> rounds{};
    std::array<Flight, lanes> flights{};
    std::array<std::array<int, 8>, lanes> rows{};
    std::array<Beat, lanes> payload{};
    std::array<Code, lanes> backing{}, initial{}, clean{};
    const Beat y_new = pattern(0xb4);
    const Code y_new_code = encode(y_new);
    Host host_r{}, host_w{};

    void need(bool ok, const char* what) {
        ++checks;
        if (!ok) throw std::runtime_error(std::string(phase) + " c" +
                                          std::to_string(cycle) + ": " + what);
    }
    Round& current() {
        need(runs && runs > reports, "no exact old accepted active span");
        return rounds.at(runs - 1);
    }
    bool corrected(unsigned l) const { return !media_case && runs == 1 && l == X; }
    bool media(unsigned l) const { return media_case && runs == 1 && l == Q; }
    bool repair_owed() const {
        const auto& f = flights[X];
        return f.kind == RepairWrite && f.cas && !f.paid;
    }
    bool second_read_owed() const {
        const auto& f = flights[X];
        return runs == 2 && f.kind == ScrubRead && f.cas && !f.paid;
    }
    const Beat& host_value(unsigned l) const {
        return l == Y && host_w.native ? y_new : payload[l];
    }
    const Beat& write_value(unsigned l, Kind k) const {
        return k == HostWrite ? y_new : payload[l];
    }
    const Code& write_code(unsigned l, Kind k) const {
        return k == HostWrite ? y_new_code : clean[l];
    }
    LaneReceipt child_receipt(unsigned l) const {
        return {d.child_rsp_status[l], d.child_rsp_next[l], d.child_rsp_attempted[l],
            d.child_rsp_clean[l], d.child_rsp_repaired[l], bit(d.child_rsp_failed, l),
            d.child_rsp_failed_addr[l], d.child_rsp_port[l], d.child_rsp_elapsed[l]};
    }
    LaneReceipt parent_receipt(unsigned l) const {
        return {d.span_rsp_lane_status[l], d.span_rsp_lane_next_addr[l],
            d.span_rsp_lane_attempted[l], d.span_rsp_lane_clean[l], d.span_rsp_lane_repaired[l],
            bit(d.span_rsp_lane_failed_valid, l), d.span_rsp_lane_failed_addr[l],
            d.span_rsp_lane_port_status[l], d.span_rsp_lane_elapsed_cycles[l]};
    }
    LaneReceipt public_receipt(unsigned l) const {
        return {d.round_lane_status[l], d.round_lane_next_addr[l], d.round_lane_attempted[l],
            d.round_lane_clean[l], d.round_lane_repaired[l], bit(d.round_lane_failed_valid, l),
            d.round_lane_failed_addr[l], d.round_lane_port_status[l], d.round_lane_elapsed_cycles[l]};
    }

    void controls() {
        need(d.storage_format == rs_format && bool(d.media_open) == bool(format) &&
            bool(d.media_format_ready) == !format && !d.media_format_fault,
            "one real accepted RS media declaration did not exclusively open the mount");
        need(!d.parked && !d.patrol_owner_protocol_fault && !d.span_protocol_fault &&
            !d.guard_protocol_fault && !d.lane_guard_protocol_fault && !d.router_protocol_fault &&
            !d.patrol_protocol_fault && !d.phy_protocol_fault && !d.axi_write_protocol_fault &&
            !d.axi_read_protocol_fault && !d.axi_rmw_corrected_pulse && !d.axi_read_corrected_pulse,
            "unexpected transport, cadence, span or correction attribution fault");
        need(bool(d.format_take) == bool(d.media_format_valid && d.media_format_ready) &&
            bool(d.span_take) == bool(d.span_run_valid && d.span_run_ready),
            "passive format or span take did not match the real interface");
        if (!d.media_open)
            need(!d.arm_ready && !d.span_run_valid && !d.span_rsp_valid && !d.span_busy &&
                !d.lane_native_req_valid && !d.s_awready && !d.s_wready && !d.s_arready &&
                !d.round_valid, "closed mount leaked cadence, demand or public permission");
        if (d.format_take) {
            need(!format && d.media_format == rs_format && !d.arm_ready && !d.span_take,
                "media declaration paid a same-edge ARM or span");
            ++format;
        }
        if (d.arm_valid && d.arm_ready) {
            need(d.media_open && !d.active && !d.span_run_valid && runs == reports && !offered &&
                d.arm_epoch == (arms ? epoch1 : epoch0) && d.arm_period_cycles == period &&
                d.arm_rounds == (arms ? 1u : quota) && arms < (media_case ? 2u : 1u),
                "ARM changed the allowed epoch/timer or reused an owned span");
            accepted_epoch = d.arm_epoch;
            epoch_runs = 0;
            origin = cycle;
            ++arms;
            allow_run = true;
        }
        if (d.disable_valid && d.disable_ready) {
            need(!media_case && !stops && arms == 1 && runs == 2 && reports == 1 &&
                second_read_owed() && !bit(d.phy_cpl_valid, X) &&
                d.disable_epoch == accepted_epoch && d.active && d.stopping,
                "DISABLE was not accepted concurrently with the original live READ debt");
            disable_at = cycle;
            ++stops;
        }
        if (d.span_run_valid) {
            need(allow_run && runs == reports && runs < rounds.size() && arms && d.active &&
                d.span_run_tag == last_tag + 1 && d.span_run_start_addr == span_start &&
                d.span_run_end_addr == span_end && d.span_run_max_attempts == quota &&
                d.span_run_max_lane_cycles == lane_cycles && d.span_run_gap_cycles == gap,
                "unowned autonomous RUN or changed immutable full span geometry");
            if (!offered) {
                need(cycle == origin + period + 1,
                    "first actual RUN offer did not wait one full interval from real ARM or result pay");
                offered = cycle;
            }
            if (d.span_take) {
                auto& r = rounds[runs++];
                r.epoch = accepted_epoch; r.index = ++epoch_runs; r.tag = d.span_run_tag;
                r.offer = offered; r.take = cycle;
                offered = 0; last_tag = r.tag;
            }
        } else {
            need(!offered, "old exposed RUN was withdrawn before its accepted edge");
        }
    }

    void results() {
        need(bool(d.span_rsp_valid) == bool(d.round_valid) &&
            bool(d.span_rsp_ready) == bool(d.round_valid && d.round_ready),
            "exact internal span and outward payment diverged");
        if (runs > reports && current().first_report)
            need(d.round_valid, "old held outward result withdrew before payment");
        if (!d.round_valid) return;
        auto& r = current();
        const bool first_bad = media(Q), first_repaired = corrected(X);
        need(r.launch == mask && r.receive == mask && r.last_child < cycle &&
            d.round_epoch == r.epoch && d.round_index == r.index && d.round_span_tag == r.tag &&
            d.round_status == (first_bad ? media_error : 0u) &&
            d.round_start_addr == span_start && d.round_end_addr == span_end &&
            d.round_plan_end_addr == span_end && d.round_target_mask == mask &&
            d.round_launch_mask == mask && d.round_receipt_mask == mask &&
            d.round_total_attempted == 3 && d.round_total_clean == (first_bad || first_repaired ? 2u : 3u) &&
            d.round_total_repaired == unsigned(first_repaired), "typed result did not match the joined paid lanes");
        need(d.span_rsp_tag == d.round_span_tag && d.span_rsp_status == d.round_status &&
            d.span_rsp_start_addr == d.round_start_addr && d.span_rsp_end_addr == d.round_end_addr &&
            d.span_rsp_plan_end_addr == d.round_plan_end_addr && d.span_rsp_target_mask == d.round_target_mask &&
            d.span_rsp_launch_mask == d.round_launch_mask && d.span_rsp_receipt_mask == d.round_receipt_mask &&
            d.span_rsp_total_attempted == d.round_total_attempted && d.span_rsp_total_clean == d.round_total_clean &&
            d.span_rsp_total_repaired == d.round_total_repaired, "outward changed the real old raw aggregate");
        for (unsigned l = 0; l < lanes; ++l)
            need(parent_receipt(l) == r.lane[l].receipt && public_receipt(l) == r.lane[l].receipt,
                "outward changed an actual full child receipt or fabricated a nonmember lane");
        need(!d.span_run_valid && !r.pay, "new RUN overlapped an older held result");
        if (!r.first_report) r.first_report = cycle;
        if (!d.round_ready) ++r.hold;
        else {
            r.pay = cycle; ++reports; origin = cycle;
            allow_run = !first_bad && !stops && r.index < (arms > 1 ? 1u : quota);
        }
    }

    void child_io() {
        need(!(d.child_run_fire & ~d.child_run_valid) && d.child_rsp_fire == d.child_rsp_valid &&
            !(d.scrub_rsp_fire & ~d.scrub_rsp_valid), "selected child paid an unoffered record");
        for (unsigned l = 0; l < lanes; ++l) {
            const unsigned selected = 1u << l;
            if (!bit(d.child_run_valid | d.patrol_reserve_fire | d.scrub_req_valid |
                d.scrub_rsp_valid | d.child_rsp_valid, l)) continue;
            auto& r = current();
            need(mask & selected, "unselected lane entered an autonomous patrol");
            auto& s = r.lane[l];
            if (bit(d.child_run_valid, l)) {
                need(!s.launched && r.take < cycle && d.child_run_tag[l] == r.tag &&
                    d.child_run_start[l] == lane_byte(l) && d.child_run_end[l] == lane_byte(l) + 64 &&
                    d.child_run_cap[l] == 1 && d.child_run_cycles[l] == lane_cycles &&
                    d.child_run_gap[l] == gap, "real child run lost lane-local stripe, tag or cap");
                if (bit(d.child_run_fire, l)) { s.launched = true; r.launch |= selected; ++child_launched; }
            }
            if (bit(d.patrol_reserve_fire, l)) {
                need(s.launched && !s.reserved, "patrol reservation lacked a selected accepted child");
                s.reserved = true;
            }
            if (bit(d.scrub_req_valid, l)) {
                need(s.reserved && !s.escrow && d.scrub_req_op[l] == scrub_op &&
                    d.scrub_req_beat[l] == (address[l] >> 6) && bit(d.scrub_req_zero, l),
                    "SCRUB did not carry original global stripe and zero operands");
                if (bit(d.scrub_req_ready, l)) {
                    s.escrow = true; s.escrow_at = cycle; s.tag = d.scrub_req_tag[l]; ++scrub_accepted;
                }
            }
            if (bit(d.scrub_rsp_valid, l)) {
                need(s.guard && s.read_done && (!corrected(l) || s.write_done) && !s.scrub_paid &&
                    d.scrub_rsp_tag[l] == s.tag && d.scrub_rsp_op[l] == scrub_op &&
                    bit(d.scrub_rsp_zero, l) && bit(d.scrub_rsp_corrected, l) == corrected(l) &&
                    bit(d.scrub_rsp_error, l) == media(l),
                    "SCRUB terminal lacked exact old guard debt or appropriate physical outcome");
                if (bit(d.scrub_rsp_fire, l)) { s.scrub_paid = true; ++guard_terms; }
            }
            if (bit(d.child_rsp_fire, l)) {
                const auto raw = child_receipt(l);
                const bool err = media(l), ce = corrected(l);
                const LaneReceipt expected{err ? media_error : 0u, lane_byte(l) + (err ? 0u : 64u),
                    1, unsigned(!err && !ce), unsigned(ce), unsigned(err), err ? lane_byte(l) : 0u,
                    err ? port_media_error : 0u, raw.elapsed};
                need(s.scrub_paid && !s.received && d.child_rsp_tag[l] == r.tag &&
                    raw.elapsed && raw.elapsed < lane_cycles && raw == expected,
                    "actual child result lost native debt, local cursor, elapsed count or exact typed outcome");
                s.received = true; s.receipt = raw; r.receive |= selected; r.last_child = cycle; ++child_received;
            }
        }
    }

    void host_bridge() {
        need(!(d.bridge_req_fire & ~d.bridge_req_valid) && !(d.bridge_rsp_fire & ~d.bridge_rsp_valid),
            "AXI adapter reported a transfer with nothing offered");
        for (const auto c : {writer, reader}) {
            auto& h = c == writer ? host_w : host_r;
            if (bit(d.bridge_req_valid, c)) {
                need(h.live && !h.booked && h.payload_paid && d.bridge_req_op[c] == (c == writer ? write_op : read_op) &&
                    d.bridge_req_beat[c] == (address[h.lane] >> 6) &&
                    d.bridge_req_strobe[c] == (c == writer ? full : 0) &&
                    unpack<64>(d.bridge_req_data[c]) == (c == writer ? y_new : Beat{}),
                    "foreground adapter offer lost original full-strobe data or read identity");
                if (bit(d.bridge_req_fire, c)) { h.booked = true; h.tag = d.bridge_req_tag[c]; }
            }
            if (bit(d.bridge_rsp_valid, c)) {
                need(h.live && h.booked && h.guard && h.native && !h.lower &&
                    d.bridge_rsp_tag[c] == h.tag && d.bridge_rsp_op[c] == (c == writer ? write_op : read_op) &&
                    !bit(d.bridge_rsp_error | d.bridge_rsp_corrected, c) &&
                    unpack<64>(d.bridge_rsp_data[c]) == (c == writer ? Beat{} : host_value(h.lane)),
                    "foreground native adapter response changed real operation, tag or accepted bytes");
                if (bit(d.bridge_rsp_fire, c)) { h.lower = true; ++guard_terms; }
            }
        }
    }

    void guard_io() {
        for (unsigned l = 0; l < lanes; ++l) {
            const unsigned fire = d.lane_guard_fire[l];
            need(fire == unsigned(d.lane_guard_valid[l] & d.lane_guard_ready[l]) &&
                !(fire & (fire - 1u)), "lane guard fabricated or duplicated admission");
            for (unsigned c = 0; c < first_patrol + lanes; ++c) if (bit(fire, c)) {
                const unsigned op = d.lane_guard_op[l][c], tag = d.lane_guard_tag[l][c];
                need(d.lane_guard_beat[l][c] == local(l), "guard routed to wrong local byte-derived beat");
                if (c == writer || c == reader) {
                    auto& h = c == writer ? host_w : host_r;
                    need(h.live && h.booked && !h.guard && h.lane == l && h.tag == tag &&
                        op == (c == writer ? write_op : read_op), "guard changed the actual host adapter owner");
                    if (l == X) need(repair_owed() && !allow_repair, "younger same-beat READ did not enter the real guard during repair");
                    h.guard = true;
                } else {
                    auto& s = current().lane[l];
                    need(c == first_patrol + l && s.escrow && s.escrow_at < cycle &&
                        !s.guard && s.tag == tag && op == scrub_op,
                        "patrol ingress lacked an older exact captured SCRUB escrow");
                    s.guard = true;
                }
            }
        }
    }

    void native_io() {
        for (unsigned l = 0; l < lanes; ++l) {
            auto& f = flights[l];
            if (bit(d.lane_native_req_valid, l)) {
                Lane* owner = runs > reports ? &rounds[runs - 1].lane[l] : nullptr;
                const bool w = bit(d.lane_native_req_write, l);
                Kind k = None;
                if (owner && owner->guard && !owner->scrub_paid && !owner->read_begin) k = ScrubRead;
                else if (owner && owner->guard && owner->read_done && corrected(l) && !owner->write_begin) k = RepairWrite;
                else if (w && host_w.live && host_w.guard && !host_w.started && host_w.lane == l) k = HostWrite;
                else if (!w && host_r.live && host_r.guard && !host_r.started && host_r.lane == l) k = HostRead;
                need(k != None && w == writing(k) && f.kind == None &&
                    d.lane_native_req_beat[l] == local(l) &&
                    unpack<64>(d.lane_native_req_data[l]) == (w ? write_value(l, k) : Beat{}),
                    "native offer lost scoping, corrected payload or reached an unpaid same-line owner");
                // Stock releases the same-beat blocker at the accepted native reply,
                // not at the later, separately checked SCRUB client receipt.
                if (k == HostRead && l == X)
                    need(owner && owner->write_done && backing[X] == clean[X],
                        "foreground same-beat READ reached the native port before paid repair");
                if (bit(d.lane_native_req_ready, l)) {
                    f.kind = k; f.native_tag = d.lane_native_req_tag[l];
                    f.corrected = k == ScrubRead && corrected(l); f.error = k == ScrubRead && media(l);
                    if (k == ScrubRead) owner->read_begin = true;
                    else if (k == RepairWrite) owner->write_begin = true;
                    else if (k == HostRead) host_r.started = true;
                    else host_w.started = true;
                }
            }
            if (bit(d.lane_native_rsp_valid, l)) {
                const bool w = writing(f.kind);
                need(f.kind != None && f.cas && f.paid && bit(d.lane_native_rsp_ready, l) &&
                    d.lane_native_rsp_tag[l] == f.native_tag && bit(d.lane_native_rsp_write, l) == w &&
                    bit(d.lane_native_rsp_corrected, l) == f.corrected && bit(d.lane_native_rsp_error, l) == f.error &&
                    unpack<64>(d.lane_native_rsp_data[l]) == ((w || f.error) ? Beat{} :
                        (f.kind == HostRead ? host_value(l) : payload[l])),
                    "native terminal did not pay the exact actual PHY direction/tag/correction/data");
                if (f.kind == ScrubRead) current().lane[l].read_done = true;
                else if (f.kind == RepairWrite) current().lane[l].write_done = true;
                else if (f.kind == HostRead) host_r.native = true;
                else host_w.native = true;
                if (w) need(backing[l] == write_code(l, f.kind), "WRITE terminal before exact physical payment");
                if (f.corrected) ++model_corrected;
                if (f.error) ++model_error_reads;
                f = {}; ++native_terms;
            }
        }
    }

    void drive_phy() {
        d.phy_cmd_ready = 15;
        d.phy_cpl_valid = d.phy_cpl_error = d.phy_cpl_write = 0;
        for (unsigned l = 0; l < lanes; ++l) {
            const auto& f = flights[l];
            if (!f.cas || f.paid || cycle < f.due || (f.kind == RepairWrite && !allow_repair) ||
                (l == X && runs == 2 && f.kind == ScrubRead && !allow_second_read)) continue;
            d.phy_cpl_valid |= 1u << l;
            if (writing(f.kind)) d.phy_cpl_write |= 1u << l;
            if (f.error) d.phy_cpl_error |= 1u << l;
            d.phy_cpl_token[l] = f.token;
            pack(d.phy_cpl_rcode[l], writing(f.kind) ? Code{} : f.bytes);
        }
    }

    void phy_io() {
        for (unsigned l = 0; l < lanes; ++l) {
            auto& f = flights[l];
            if (bit(d.phy_cmd_valid & d.phy_cmd_ready, l)) {
                const unsigned op = d.phy_cmd_op[l], bank = d.phy_cmd_bank[l],
                    row = d.phy_cmd_row[l], col = d.phy_cmd_col[l];
                const auto bytes = unpack<72>(d.phy_cmd_wcode[l]);
                need(op <= phy_ref && bank < 8, "unrecognized physical command");
                int& old_row = rows[l][bank];
                if (op == phy_read || op == phy_write) {
                    const bool w = op == phy_write;
                    need(f.kind != None && !f.cas && old_row == int(row) && w == writing(f.kind) &&
                        (row * 8 + bank) * 64 + col == local(l) &&
                        bytes == (w ? write_code(l, f.kind) : Code{}),
                        "actual CAS lost decoded row/column, direction, original owner or independent RS code");
                    if (w) need(backing[l] == initial[l], "model storage changed before real matching WRITE completion");
                    f.cas = true; f.token = d.phy_cmd_token[l]; f.due = cycle + 4;
                    f.bytes = w ? bytes : backing[l];
                    if (w) ++wr; else ++rd;
                } else {
                    need(!d.phy_cmd_token[l] && bytes == Code{}, "ACT/PRE/REF carried demand token or codeword");
                    if (op == 0) { need(old_row == -1, "ACT entered an open modeled bank"); old_row = int(row); }
                    else if (op == 1) { need(old_row >= 0, "PRE lacked its actual bank row"); old_row = -1; }
                    else need(old_row == -1, "accepted REF while its modeled bank remained open");
                }
            }
            if (bit(d.phy_cpl_valid, l)) {
                const bool w = writing(f.kind);
                need(f.cas && !f.paid && bit(d.phy_cpl_ready, l) && cycle >= f.due &&
                    bit(d.phy_cpl_write, l) == w && bit(d.phy_cpl_error, l) == f.error &&
                    d.phy_cpl_token[l] == f.token &&
                    unpack<72>(d.phy_cpl_rcode[l]) == (w ? Code{} : backing[l]),
                    "modeled PHY return failed to pay genuine lane-local token/direction/body");
                if (w) backing[l] = f.bytes;
                if (f.error) first_error_at = cycle;
                f.paid = true; ++phy_terms;
            }
        }
    }

    void axi_io() {
        const bool ar = d.s_arvalid && d.s_arready, aw = d.s_awvalid && d.s_awready,
            w = d.s_wvalid && d.s_wready;
        need(bool(d.reader_ar_take) == ar && bool(d.writer_aw_take) == aw &&
            bool(d.writer_w_take) == w && bool(d.reader_r_take) == bool(d.s_rvalid && d.s_rready),
            "visible AXI acceptance did not match actual gated leaf events");
        if (ar) {
            need(!host_r.live && d.s_araddr == address[host_r.lane] && d.s_arid == host_r.id &&
                !d.s_arlen && d.s_arsize == 6 && d.s_arburst == 1 && !d.s_arlock &&
                d.axi_read_drained, "accepted AR changed single-beat original identity or drained early");
            host_r.live = host_r.payload_paid = true; ++accepted_ar;
        }
        if (aw) {
            need(!host_w.live && d.s_awaddr == address[Y] && d.s_awid == host_w.id &&
                !d.s_awlen && d.s_awsize == 6 && d.s_awburst == 1 && !d.s_awlock,
                "accepted peer AW changed original geometry");
            host_w.live = true; ++accepted_aw;
        }
        if (w) {
            need(host_w.live && !host_w.payload_paid && d.s_wlast && d.s_wstrb == full &&
                unpack<64>(d.s_wdata) == y_new, "accepted peer W changed original operand/mask/LAST");
            host_w.payload_paid = true; ++accepted_w;
        }
        if (host_r.held) need(d.s_rvalid, "AXI R did not hold original owned head");
        if (d.s_rvalid) {
            need(host_r.live && host_r.lower && host_r.native && d.s_rid == host_r.id &&
                !d.s_rresp && d.s_rlast && unpack<64>(d.s_rdata) == host_value(host_r.lane),
                "AXI R did not carry actual accepted clean physical data and original ID/LAST");
            host_r.held = !d.s_rready;
            if (d.s_rready) { host_r.live = false; ++paid_r; }
            else ++held_r;
        }
        if (host_w.held) need(d.s_bvalid, "AXI B did not retain the older response");
        if (d.s_bvalid) {
            need(host_w.live && host_w.lower && host_w.native && d.s_bid == host_w.id &&
                !d.s_bresp && backing[Y] == y_new_code, "AXI B lacked independent genuine stock peer WRITE");
            host_w.held = !d.s_bready;
            if (d.s_bready) {
                need(repair_owed() && !allow_repair, "foreground peer B did not pay during true other-lane repair");
                host_w.live = false; ++paid_b; ++overlap_b;
            } else ++held_b;
        }
    }

    void tick() {
        need(cycle < 5000, "bounded mounted witness exhausted");
        d.clk = 0; drive_phy(); d.eval();
        if (repair_owed() && !allow_repair) {
            need(!d.round_valid && !d.s_rvalid && !bit(d.phy_cpl_valid, X) && backing[X] == initial[X],
                "physical repair completion withheld but data/result/foreground advanced");
            ++repair_wait;
            if (host_r.guard) {
                need(!bit(d.lane_native_req_valid, X) && !bit(d.child_rsp_valid, X),
                    "accepted foreground guard debt bypassed the actual old corrective WRITE");
                ++overlap_x;
            }
        }
        if (second_read_owed() && !allow_second_read) {
            need(!bit(d.phy_cpl_valid, X) && !bit(d.child_rsp_valid, X) && !d.round_valid &&
                backing[X] == clean[X], "second child or aggregate paid before its real old physical READ");
            ++second_wait;
        }
        controls();
        results();
        host_bridge();
        guard_io();
        native_io();
        phy_io();
        child_io();
        axi_io();
        const bool take_format = d.format_take, take_arm = d.arm_valid && d.arm_ready,
            take_disable = d.disable_valid && d.disable_ready, take_aw = d.s_awvalid && d.s_awready,
            take_w = d.s_wvalid && d.s_wready, take_ar = d.s_arvalid && d.s_arready;
        d.clk = 1; d.eval(); ++cycle; d.clk = 0;
        if (take_format) d.media_format_valid = 0;
        if (take_arm) d.arm_valid = 0;
        if (take_disable) d.disable_valid = 0;
        if (take_aw) d.s_awvalid = 0;
        if (take_w) d.s_wvalid = 0;
        if (take_ar) d.s_arvalid = 0;
        d.eval();
    }

    template <class F>
    void until(F f, const char* why) {
        for (unsigned n = 0; !f() && n < 1400; ++n) tick();
        need(f(), why);
    }

    void delay(unsigned n) { while (n--) tick(); }

    void arm(unsigned epoch, unsigned count) {
        need(!d.arm_valid && !d.active && runs == reports, "duplicate administrative intake");
        const unsigned before = arms;
        d.arm_valid = 1; d.arm_epoch = epoch; d.arm_period_cycles = period; d.arm_rounds = count;
        until([&] { return arms > before; }, "authoritative ARM did not pay on its own edge");
    }

    void offer_read(unsigned l, unsigned id) {
        need(!host_r.live && !d.s_arvalid && !d.s_rvalid, "two AXI AR owners in one fixture slot");
        host_r = {}; host_r.lane = l; host_r.id = id;
        d.s_arvalid = 1; d.s_araddr = address[l]; d.s_arid = id;
        until([&] { return host_r.live; }, "stock AR idle slot did not accept an independent request");
    }

    void take_read() {
        const unsigned before = paid_r;
        until([&] { return d.s_rvalid; }, "real data did not reach AXI R");
        delay(5);
        d.s_rready = 1; tick(); d.s_rready = 0;
        need(paid_r == before + 1 && d.axi_read_drained, "AXI R failed to pay exactly one original accepted ID");
    }

    void write_peer() {
        host_w = {}; host_w.lane = Y; host_w.id = 0x35;
        d.s_awid = host_w.id; d.s_awaddr = address[Y]; d.s_awvalid = 1;
        until([&] { return host_w.live; }, "independent real lane0 AW did not accept");
        d.s_wvalid = 1; d.s_wstrb = full; d.s_wlast = 1; pack(d.s_wdata, y_new);
        until([&] { return host_w.payload_paid; }, "real full-lane W did not accept");
        until([&] { return d.s_bvalid; }, "independent real peer WRITE did not expose its own B");
        delay(7);
        d.s_bready = 1; tick(); d.s_bready = 0;
        need(paid_b == 1 && overlap_b == 1 && repair_owed() && !d.s_rvalid,
            "separate host WRITE did not finish while old repair and exact younger same-beat read were owed");
    }

    void take_round(unsigned hold) {
        const unsigned before = reports;
        until([&] { return d.round_valid; }, "real held outward autonomous result never arrived");
        delay(hold);
        need(d.round_valid && !d.round_ready && reports == before, "old result was spent while READY was held low");
        d.round_ready = 1; tick(); d.round_ready = 0;
        need(reports == before + 1 && !d.round_valid && rounds[before].hold >= hold,
            "public result did not exactly once pay its retained bound raw record");
    }

    void quiet() {
        const unsigned old_runs = runs, old_reports = reports;
        for (unsigned n = 0; n < 2 * period + 5; ++n) {
            tick();
            need(!d.active && !d.stopping && !d.span_run_valid && !d.span_busy && !d.round_valid &&
                d.media_open && runs == old_runs && reports == old_reports, "stopped session started a new autonomous round");
            ++quiet_cycles;
        }
    }

    void positive() {
        phase = "ARM then independently retiring AXI peer behind an actual withheld corrective PHY write";
        allow_repair = false;
        arm(epoch0, quota);
        until([&] { return repair_owed(); }, "true corrective WRITE did not reach modeled PHY");
        offer_read(X, 0x93);
        until([&] { return host_r.guard; }, "younger immutable same-beat AR did not enter its real guard");
        write_peer();
        delay(9);
        need(overlap_x >= 9 && repair_owed() && host_r.live && backing[X] == initial[X] &&
            backing[Y] == y_new_code && runs == 1 && reports == 0, "overlap did not preserve true delayed repair and AXI ownership");
        allow_repair = true;
        phase = "physical repair paid and old report remains held across host waits";
        until([&] { return d.round_valid; }, "first autonomous joined repair result never arrived");
        take_read();
        offer_read(Y, 0x47); take_read();
        take_round(2 * period + 1);
        need(runs == 1 && reports == 1 && backing[X] == clean[X] && d.active,
            "first accepted result did not leave only next cadence pending");
        phase = "separate automatic clean round and exact stop during genuine second READ debt";
        allow_second_read = false;
        until([&] { return second_read_owed(); }, "second automatically issued span lacked real selected READ");
        need(arms == 1 && rounds[1].epoch == epoch0 && rounds[1].index == 2 &&
            rounds[1].offer - rounds[0].pay == period + 1 && !stops && d.active,
            "later RUN did not descend from the previous true public payment");
        d.disable_valid = 1; d.disable_epoch = epoch0;
        until([&] { return stops == 1; }, "exact in-flight disable never paid");
        delay(9);
        need(d.stopping && d.active && second_wait >= 9 && second_read_owed(),
            "DISABLE abandoned already accepted old physical transport or did not latch stopping");
        allow_second_read = true;
        take_round(7);
        need(!d.active && !d.stopping && disable_at > rounds[1].take &&
            rounds[1].pay > disable_at && d.media_open, "disabled old result did not finish cleanly, once");
        quiet();
        offer_read(Y, 0x5a); take_read();
        need(arms == 1 && stops == 1 && rd == 9 && wr == 2 && paid_r == 3 && paid_b == 1 &&
            accepted_r_consistent() && overlap_b == 1 && overlap_x >= 9 && held_r >= 15 && held_b >= 7 &&
            repair_wait > overlap_x && second_wait >= 9 && model_corrected == 1 && !model_error_reads &&
            backing[X] == clean[X] && backing[Y] == y_new_code,
            "positive host/physical accounting or repair/no-repeat evidence did not reconcile");
    }

    bool accepted_r_consistent() const { return accepted_ar == paid_r && accepted_aw == paid_b && accepted_w == paid_b; }

    void media_fault() {
        phase = "true matching stripe3 PHY READ error and stable paid typed failure";
        arm(epoch0, quota);
        take_round(11);
        need(first_error_at > rounds[0].take && first_error_at < rounds[0].first_report &&
            !d.active && !d.stopping && !d.parked && !wr && rd == 3 && model_error_reads == 1 &&
            backing == initial && !d.arm_ready,
            "business media error was not linked to matching old PHY debt or failed to stop/reject stale ARM");
        phase = "no autonomous retry after paid media error; separate healthy host traffic";
        quiet();
        offer_read(Y, 0x47); take_read();
        phase = "real newer explicitly authorized rearm, distinct one-shot epoch and tag";
        arm(epoch1, 1);
        take_round(7);
        need(arms == 2 && rounds[0].epoch == epoch0 && rounds[1].epoch == epoch1 &&
            rounds[0].index == 1 && rounds[1].index == 1 && rounds[1].tag != rounds[0].tag &&
            !d.active && !d.stopping && !stops && rd == 7 && !wr && paid_r == 1 && !paid_b &&
            accepted_r_consistent() && !model_corrected && model_error_reads == 1 && backing == initial,
            "newer explicit epoch failed to acquire a new correct one-shot authority or changed physical storage");
    }

public:
    explicit Fixture(bool media_enabled) : media_case(media_enabled) {
        for (unsigned l = 0; l < lanes; ++l) {
            payload[l] = pattern(0x17 + 19*l);
            clean[l] = encode(payload[l]); backing[l] = clean[l]; rows[l].fill(-1);
            for (unsigned j = 0; j < l; ++j) need(clean[l] != clean[j], "aliased independent modeled stripe data");
        }
        if (!media_case) {
            backing[X][0] ^= 0xa1; backing[X][1] ^= 0x13;
            need(backing[X] != clean[X], "expected one corrupt symbol in each interleave");
        }
        initial = backing;
        need(y_new_code != clean[Y], "peer foreground write had no distinguishable payload");
    }

    void run() {
        d.clk = 0; d.reset = 1;
        d.arm_valid = d.disable_valid = d.round_ready = 0;
        d.arm_epoch = d.disable_epoch = d.arm_period_cycles = d.arm_rounds = 0;
        d.media_format_valid = 0; d.media_format = 0;
        d.s_awvalid = d.s_wvalid = d.s_bready = d.s_arvalid = d.s_rready = 0;
        d.s_awaddr = d.s_araddr = 0; d.s_awid = d.s_arid = 0;
        d.s_awlen = d.s_arlen = 0; d.s_awsize = d.s_arsize = 6;
        d.s_awburst = d.s_arburst = 1; d.s_awlock = d.s_arlock = 0;
        d.s_wstrb = d.s_wlast = 0; pack(d.s_wdata, Beat{});
        d.foreground_busy_hint = d.phy_cmd_ready = d.phy_cpl_valid = d.phy_cpl_write = d.phy_cpl_error = 0;
        for (unsigned l = 0; l < lanes; ++l) { d.phy_cpl_token[l] = 0; pack(d.phy_cpl_rcode[l], Code{}); }
        for (unsigned n = 0; n < 3; ++n) { d.eval(); d.clk = 1; d.eval(); d.clk = 0; }
        d.reset = 0; d.eval();
        phase = "media admission before any autonomous cadence";
        // Inspect a syntactically legal ARM tuple while the media is still closed,
        // but do not assert VALID until the real declaration has paid.
        d.arm_epoch = epoch0; d.arm_period_cycles = period; d.arm_rounds = quota;
        delay(8);
        d.media_format_valid = 1; d.media_format = rs_format;
        until([&] { return d.media_open; }, "real RS media declaration did not open");
        if (media_case) media_fault(); else positive();
        phase = "final independent transport reconciliation";
        need(format == 1 && runs == 2 && reports == 2 && child_launched == 6 &&
            child_received == 6 && scrub_accepted == 6 && phy_terms == rd + wr &&
            native_terms == phy_terms && guard_terms == 6 + paid_b + paid_r &&
            quiet_cycles == 2 * period + 5 && !d.active && !d.stopping && !d.round_valid &&
            !d.span_busy && !d.span_run_valid && !d.s_bvalid && !d.s_rvalid && d.axi_read_drained,
            "mounted results, span children, host adapters and true physical debt did not reconcile");
        for (unsigned l = 0; l < lanes; ++l) {
            need(flights[l].kind == None, "stranded PHY/native owner");
            if (l != Y && l != X) need(backing[l] == initial[l], "unexpected sibling model storage change");
        }
        std::cout << "PASS hbm3e_axi_banked_guarded_rs_autonomous_" << (media_case ? "read_media_error" : "mounted")
                  << " checks=" << checks << " cycles=" << cycle << " arms=" << arms << " disables=" << stops
                  << " runs=" << runs << " reports=" << reports << " child_launches=" << child_launched
                  << " child_reports=" << child_received << " scrub_accepts=" << scrub_accepted
                  << " aw=" << accepted_aw << " w=" << accepted_w << " b=" << paid_b
                  << " ar=" << accepted_ar << " r=" << paid_r << " phy_reads=" << rd << " phy_writes=" << wr
                  << " phy_returns=" << phy_terms << " native_returns=" << native_terms << " guard_returns=" << guard_terms
                  << " corrected_reads=" << model_corrected << " media_read_errors=" << model_error_reads
                  << " overlap_b=" << overlap_b << " same_beat_wait=" << overlap_x
                  << " repair_wait=" << repair_wait << " disable_debt=" << second_wait
                  << " disable_at=" << disable_at << " media_error_at=" << first_error_at << " quiet=" << quiet_cycles
                  << " r1_epoch=" << rounds[0].epoch << " r2_epoch=" << rounds[1].epoch
                  << " r1_tag=" << rounds[0].tag << " r2_tag=" << rounds[1].tag
                  << " r1_index=" << rounds[0].index << " r2_index=" << rounds[1].index
                  << " r1_run=" << rounds[0].take << " r2_run=" << rounds[1].take
                  << " r1_pay=" << rounds[0].pay << " r2_pay=" << rounds[1].pay
                  << " r1_held=" << rounds[0].hold << " r2_held=" << rounds[1].hold << '\n';
        d.final();
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        if (argc == 1) Fixture(false).run();
        else if (argc == 2 && std::string(argv[1]) == "--read-media-error") Fixture(true).run();
        else throw std::runtime_error("expected no argument or --read-media-error");
        return 0;
    } catch (const std::exception& err) {
        std::cerr << "FAIL hbm3e_axi_banked_guarded_rs_autonomous: " << err.what() << '\n';
        return 1;
    }
}

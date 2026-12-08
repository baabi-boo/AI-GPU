#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the exact P104 serial-fill fixture onto the P111 audited lender.

Keep the existing AXI, writer, filter, native and independent RS scoreboards.
The added c4 ledger treats an original WRITE/B, its actual later READ
payment, an accepted audit receipt, and a real loan as distinct events.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

OLD = "hbm3e_axi_banked_guarded_rs_span_u64_fill_pair"
NEW = "hbm3e_axi_banked_guarded_rs_span_u64_audited_fill_pair"
PARENT_SHA256 = "25bcb452cdf49707367031d34d906eed78b677f2a31d8e4c088c29e639ead231"


class Projection:
    def __init__(self, raw: bytes):
        if sha256(raw).hexdigest() != PARENT_SHA256:
            raise ValueError("P111 requires the exact tracked P104 driver")
        self.original = raw
        self.source = raw.decode("utf-8")
        self.edits: list[tuple[str, str, int]] = []

    def edit(self, old: str, new: str, count: int = 1) -> None:
        if not old or not new or old == new or self.source.count(old) != count:
            raise ValueError("nonexact C++ projection site: " + repr(old[:100]))
        self.source = self.source.replace(old, new)
        self.edits.append((old, new, count))

    def replace_band(self, first: str, following: str, replacement: str) -> None:
        if self.source.count(first) != 1 or self.source.count(following) != 1:
            raise ValueError("ambiguous C++ scenario boundary")
        a, z = self.source.index(first), self.source.index(following)
        if a >= z:
            raise ValueError("reversed scenario boundary")
        self.edit(self.source[a:z], replacement)

    def end(self) -> bytes:
        restore = self.source
        for old, new, number in reversed(self.edits):
            if restore.count(new) != number:
                raise ValueError("nonexact inverse site: " + repr(new[:100]))
            restore = restore.replace(new, old)
        if restore.encode() != self.original or re.search(r"\b" + OLD + r"_top\b", self.source):
            raise ValueError("invalid inverse or historical model leaked into the new driver")
        return self.source.encode("utf-8")


AUDIT_MONITOR = r"""    bool audit_mismatch() const {return mode == Mode::UpperBAuditMismatch;}
    bool audit_media_error() const {return mode == Mode::UpperBAuditReadMedia;}
    bool audit_bad() const {return audit_mismatch() || audit_media_error();}
    bool any_b_bad() const {return failed() || audit_bad();}

    Beat backing_bytes(unsigned k) const {
        if (failed() && k == 3) return pattern(0x27 + 19 * k);
        if (audit_mismatch() && k == 3) return mismatched_b;
        return tickets[k].bytes;
    }
    void check_audit_state() {
        need(!d.audit_common_fault && !d.audit_slot_transport_fault &&
                 bool(d.audit_active) == audit_live.has_value(),
             "audit transport invented or lost a real mounted owner");
        const auto state = audit_live ? &audits[*audit_live] : nullptr;
        need(bool(d.audit_guard_owed) == bool(state && state->issued != state->paid),
             "audit guard debt did not follow exact real c4 ingress and terminal");
        need(bool(d.audit_cmd_valid) == audit_offer.has_value(),
             "audit command source withdrew or replaced a still-held actual offer");
        for (unsigned s = 0; s < slots.size(); ++s) {
            const auto& a = audits[s];
            need(bit(d.qualified_source, s) == a.qualified
                     && field(d.qualified_epoch, 32, s) == (a.qualified ? slots[s].armed_epoch : 0)
                     && bit(d.audit_slot_parked, s) == a.parked,
                 "audit ALLOW or park did not retain the exact independently paid typed source epoch");
            if (!a.qualified)
                need(!bit(d.loan_valid | d.fill_bind_ready, s),
                     "unpaid or failed audit allowed original bind/loan");
        }
        if (!audit_live)
            need(!bit(d.bridge_req_valid | d.bridge_rsp_valid, audit_client)
                     && !d.audit_rsp_valid && !d.audit_guard_owed,
                 "actual c4 transport occurred without accepted audit command");
        if (!d.media_open)
            need(!d.audit_cmd_ready && !d.audit_active && !d.audit_rsp_valid
                     && !d.qualified_source && !d.audit_slot_parked,
                 "closed format enabled audit issue, return or qualification");
    }

    void sample_audit_command() {
        if (!audit_offer) return;
        const unsigned s = *audit_offer;
        const auto& x = slots[s];
        auto& a = audits[s];
        need(d.audit_cmd_valid && d.audit_cmd_slot == s && d.audit_cmd_source_epoch == epoch[s] &&
                 !a.commands && !a.receipts && !a.qualified && !a.parked,
             "held real audit command changed the full requested epoch, slot, or owner age");
        if (!x.b_paid) {
            need(!d.audit_cmd_ready && !d.audit_active && !d.audit_rsp_valid &&
                     !bit(d.loan_valid | d.fill_bind_ready | d.qualified_source, s) &&
                     !bit(d.bridge_req_valid | d.bridge_rsp_valid, audit_client),
                 "two guarded WRITE acknowledgments substituted for original public B authority");
            if (d.media_open) {
                const unsigned expected = failed() && s == 1 ? 1u : 3u;
                need(live_aw == s && d.s_bvalid && x.mask == expected && d.s_bid == bulk_id &&
                         tickets[2 * s].writer_paid && tickets[2 * s + 1].writer_paid &&
                         bit(d.fill_bind_valid, s) && field(d.fill_bind_epoch, 32, s) == epoch[s],
                     "pre-B audit denial did not actually retain exact original B and bind offers");
                if (!d.s_bready) ++a.pre_b_hold;
            }
        }
        if (!d.audit_cmd_ready) return;
        need(!audit_live && d.media_open && x.ready_record() && x.b_count == 1 && !x.borrowed &&
                 a.pre_b_hold >= 8 && field(d.fill_lease_epoch, 32, s) == epoch[s] &&
                 !d.audit_rsp_valid && !bit(d.bridge_req_valid | d.bridge_rsp_valid, audit_client),
             "actual c4 audit accepted before the true owner B or leaked same-edge command-to-READ");
        ++a.commands;
        a.command_cycle = cycle;
        for (unsigned i = 0; i < 2; ++i) {
            const unsigned k = 2 * s + i;
            auto& t = tickets[first_audit + k];
            need(!t.enabled && tickets[k].writer_paid && tickets[k].physical_paid,
                 "audit debt was not backed by exact two distinct earlier real WRITEs");
            t.enabled = true;
            t.addr = word(k);
            t.bytes = backing_bytes(k);
            t.code = encode(t.bytes);
            t.release = false;
            t.fail = audit_media_error() && k == 3;
        }
        audit_live = s;
        audit_offer.reset();
    }
    void sample_audit_result() {
        if (!audit_live) return;
        const unsigned s = *audit_live;
        const auto& a0 = audits[s];
        if (a0.receipt_hold && !a0.receipts)
            need(d.audit_rsp_valid, "held typed audit result disappeared before its original ready edge");
        if (!d.audit_rsp_valid) return;
        auto& a = audits[s];
        const unsigned value = a.paid_status;
        const bool bad = value != audit_ok;
        const auto last = first_audit + 2 * s + 1;
        need(a.commands == 1 && !a.receipts && a.issued == 3 && a.paid == 3 &&
                 a.matches == (bad ? 1u : 3u) && a.parked == bad &&
                 tickets[last].native_paid && tickets[last].guard_paid && cycle > tickets[last].guard_cycle &&
                 d.audit_rsp_slot == s && d.audit_rsp_source_epoch == slots[s].armed_epoch &&
                 d.audit_rsp_status == value && d.audit_rsp_issued_mask == a.issued &&
                 d.audit_rsp_paid_mask == a.paid && d.audit_rsp_match_mask == a.matches &&
                 d.audit_rsp_prefix_bytes == (bad ? 64u : 128u) &&
                 bool(d.audit_rsp_fault_beat_valid) == bad &&
                 d.audit_rsp_fault_beat == (bad ? physical(word(2 * s + 1)) : 0u) &&
                 !d.audit_guard_owed && !bit(d.bridge_req_valid | d.bridge_rsp_valid, audit_client) &&
                 !bit(d.qualified_source | d.fill_bind_ready | d.loan_valid, s),
             "held typed audit result changed match/prefix, consumed credit early, or lost the exact fault beat");
        if (d.audit_rsp_ready) {
            need(a.receipt_hold == 8 && bit(d.fill_bind_valid, s)
                     && field(d.fill_bind_epoch, 32, s) == slots[s].armed_epoch,
                 "audit result was replaced, unheld, or not tested against real original bind");
            a.receipts = 1;
            a.qualified = !bad;
            audit_live.reset();
        } else {
            ++a.receipt_hold;
            if (bit(d.loan_ready, s)) ++a.blocked_ready_bind;
        }
    }
"""


SCENARIO = r"""    void offer_audit(unsigned s) {
        need(!audit_offer && !audit_live && !d.audit_cmd_valid && !d.audit_rsp_valid &&
                 !d.audit_rsp_ready && !audits[s].commands,
             "fixture tried to replace one real audit transaction");
        audit_offer = s;
        d.audit_cmd_slot = s;
        d.audit_cmd_source_epoch = epoch[s];
        d.audit_cmd_valid = 1;
        d.loan_ready |= pick(s);
    }

    void settle_audit(unsigned s) {
        auto& a = audits[s];
        until([&] { return audit_live == s; }, "own pre-B held request never accepted after actual paid original B");
        need(!audit_offer && !d.audit_cmd_valid && a.commands == 1 && slots[s].b_count == 1,
             "real audit lost the request's previously paid source epoch");
        for (unsigned i = 0; i < 2; ++i) {
            const unsigned k = first_audit + 2 * s + i;
            auto& t = tickets[k];
            phase = i ? "hold actual selected upper c4 PHY READ" : "hold actual selected lower c4 PHY READ";
            until([&] { return t.held(); }, "selected audit half never acquired a real PHY request and token");
            const auto token = *t.token;
            for (unsigned n = 0; n < audit_hold; ++n) {
                const unsigned l = lane(t.addr);
                need(audit_live == s && t.held() && t.client == audit_client && t.token == token &&
                         t.admitted && t.native && !t.native_paid && !t.guard_paid &&
                         flights[l] == k && !bit(d.phy_cpl_valid, l) && d.audit_guard_owed &&
                         a.issued == (i ? 3u : 1u) && a.paid == (i ? 1u : 0u) &&
                         !d.audit_rsp_valid && !bit(d.qualified_source | d.fill_bind_ready | d.loan_valid, s),
                     "withheld real c4 PHY token fabricated data match, typed receipt or loan");
                if (s == 0) {
                    need(tickets[2].held() && flights[2] == 2 && !tickets[2].physical_paid,
                         "A audit failed to progress under the still-owed independent B lower physical WRITE");
                    ++a.peer_write_hold;
                }
                ++t.physical_hold;
                tick();
            }
            t.release = true;
            until([&] { return t.guard_paid; }, "true c4 return did not settle its own guarded response");
            need(a.paid == (i ? 3u : 1u) && t.native_paid && t.physical_paid,
                 "actual c4 return lost exact earlier native/physical settlement");
        }
        phase = "hold actual typed audit while exact original bind and consumer READY remain offered";
        until([&] { return d.audit_rsp_valid; }, "two matched audit debts yielded no typed report");
        step(audit_hold);
        need(a.receipt_hold == audit_hold && a.blocked_ready_bind == audit_hold &&
                 !a.receipts && !a.qualified && bit(d.loan_ready, s) && bit(d.fill_bind_valid, s) &&
                 !bit(d.loan_valid | d.fill_bind_ready | d.qualified_source, s),
             "HELD audit result spent public bind or qualification without actual acceptance");
        // READY is lowered while no loan VALID exists. The original bind
        // offer remains immutable and can become a genuinely held loan.
        d.loan_ready &= ~pick(s);
        d.audit_rsp_ready = 1;
        until([&] { return a.receipts == 1; }, "exact typed audit receipt never actually accepted");
        d.audit_rsp_ready = 0;
        d.eval();
        const bool good = s == 0 || !audit_bad();
        need(!d.audit_rsp_valid && !audit_live && a.qualified == good
                 && bit(d.qualified_source, s) == good &&
                 bit(d.loan_valid, s) == good && !bit(d.fill_bind_ready, s) &&
                 bit(d.fill_bind_valid, s) &&
                 field(d.qualified_epoch, 32, s) == (good ? epoch[s] : 0),
             "only a paid original good receipt may allow the same source loan on a later edge");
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
        phase = "A guarded WRITEs settled but real B is held versus A audit, A bind and same-ID B AW";
        offer_aw(0);
        hold_lower(0);
        finish_writes(0);
        offer_audit(0);
        offer_aw(1);
        step(11);
        need(aw_hold >= 11 && live_aw == 0u && offered_aw == 1u && d.bulk_aw_window == 1
                 && !d.loan_valid && d.fill_source_write_paid_mask == 3 && audit_offer == 0u
                 && audits[0].pre_b_hold >= 11 && !d.audit_cmd_ready,
             "held same-ID contender or exact A audit/bind spent older original A response");
        take_b(0);

        phase = "real B lower PHY WR kept owed while the distinct A audit and original loan proceed";
        hold_lower(1);
        settle_audit(0);
        step(8);
        need(slots[0].loan_hold >= 8 && overlap_wait >= 8 && tickets[2].held() &&
                 d.loan_valid == 1 && audits[0].peer_write_hold == 2 * audit_hold,
             "A did not independently qualify and expose its loan while B lower PHY debt was real");
        take_loan(0);
        hold_pool_overlap();
        if (!failed()) {
            phase = "actual scalar denial on either upper source under true B lower debt";
            deny_scalar(0);
            deny_scalar(1);
        }
        phase = "check both independent public readbacks under held original B before allowing B audit";
        finish_writes(1);
        offer_audit(1);
        step(9);
        need(d.s_bvalid && slots[0].borrowed && bit(d.fill_lease_active, 0) &&
                 !d.loan_valid && !d.audit_cmd_ready && audit_offer == 1u && audits[1].pre_b_hold >= 9,
             "old original B or audit gate disturbed already owned A");
        read_back(0);
        read_back(1);
        take_b(1);
        if (!failed()) settle_audit(1);

        if (!any_b_bad()) {
            phase = "pay same real B loan, then checked B release without clearing A verification";
            step(9);
            need(d.loan_valid == 2 && d.qualified_source == 3 && d.fill_lease_active == 3 && slots[0].borrowed,
                 "second independently verified source could not be offered while A retained");
            take_loan(1);
            release_slot(1);
            need(d.fill_lease_active == 1 && d.fill_source_b_paid == 1 && slots[0].borrowed &&
                     d.qualified_source == 1 && field(d.qualified_epoch, 32, 0) == epoch[0],
                 "B checked release cleared or stole A's older verification and ownership");
            phase = "only exact A release permits strictly later A epoch, not its old evidence";
            release_slot(0);
            arm_a_again();
        } else {
            phase = "park only B; existing independently qualified A loan still releases";
            d.loan_ready = 2; // B's original exact bind was never withdrawn.
            d.loan_release_epoch = put(d.loan_release_epoch, 32, 1, epoch[1]);
            d.fill_arm_epoch = put(d.fill_arm_epoch, 32, 1, epoch[1] + 1);
            d.fill_arm_valid = 2;
            for (unsigned n = 0; n < 10; ++n) {
                tick();
                check_parked_b();
            }
            release_slot(0);
            for (unsigned n = 0; n < 12; ++n) {
                tick();
                check_parked_b();
            }
            need(d.fill_lease_active == 2 && d.fill_source_b_paid == 2 && !d.qualified_source,
                 "A actual release changed separately retained B owner or inherited audit qualification");
        }
        check_mounted_totals();
        const char* label = failed() ? "upper_b_write_media_error" : audit_mismatch() ? "upper_b_audit_mismatch"
                            : audit_media_error() ? "upper_b_audit_read_media_error" : "mounted";
        report(label);
    }

    void check_parked_b() {
        const auto& a = audits[1];
        need(d.fill_quarantined == (failed() ? 2 : 0) && bit(d.fill_lease_active, 1) &&
                 field(d.fill_lease_epoch, 32, 1) == epoch[1] &&
                 field(d.fill_status, 4, 1) == (failed() ? media : prepared) &&
                 bit(d.fill_source_b_paid, 1) && field(d.fill_source_write_paid_mask, 2, 1) == (failed() ? 1 : 3) &&
                 field(d.fill_source_paid_prefix_bytes, 8, 1) == (failed() ? 64 : 128) &&
                 bool(bit(d.fill_source_prepared, 1)) == !failed() &&
                 d.audit_slot_parked == (audit_bad() ? 2 : 0) &&
                 !d.audit_active && !d.audit_cmd_ready && !d.audit_rsp_valid && !d.audit_guard_owed &&
                 !bit(d.qualified_source | d.fill_arm_ready | d.fill_bind_ready | d.loan_valid
                             | d.fill_release_fire | d.loan_release_ready, 1) &&
                 bit(d.fill_bind_valid & d.loan_ready & d.fill_arm_valid, 1) &&
                 bool(d.audit_cmd_valid) == failed() &&
                 field(d.fill_bind_epoch, 32, 1) == epoch[1] &&
                 field(d.loan_release_epoch, 32, 1) == epoch[1] &&
                 memory[2] == tickets[2].code && memory[3] == encode(backing_bytes(3)) &&
                 (failed() ? (!a.commands && !a.receipts && !a.paid && !a.matches)
                          : (a.commands == 1 && a.receipts == 1 && a.issued == 3 &&
                             a.paid == 3 && a.matches == 1 && a.parked &&
                             a.paid_status == (audit_mismatch() ? audit_bad_value : audit_bad_media))),
             "failed B spent or conflated original writer and later audit credit or disturbed an independent peer");
        ++park_hold;
    }

    void check_mounted_totals() {
        const bool bad = any_b_bad();
        const unsigned actual_audit_reads = failed() ? 2 : 4;
        const unsigned physical_error = unsigned(failed() || audit_media_error());
        need(mounts == 1 && simultaneous_arm == 1 && slots[0].arm_count == (bad ? 1u : 2u) &&
                 slots[1].arm_count == 1 && aw_hold >= 11 && overlap_wait >= 8 &&
                 phy_writes == 4 && phy_write_paid == (failed() ? 3u : 4u) &&
                 phy_reads == 4 + actual_audit_reads && phy_errors == physical_error &&
                 audit_phy_reads == actual_audit_reads && read_while_b_held == 4 &&
                 mismatched_write_backing == unsigned(audit_mismatch()) && span_denials >= 9 &&
                 peer_release == unsigned(!bad) && failed_peer_release == unsigned(bad) &&
                 b_loan_a_live == unsigned(!bad) && park_hold == (bad ? 22u : 0u) &&
                 !live_aw && !offered_aw && !reader && !scalar && !held_b &&
                 !audit_live && bool(audit_offer) == failed() && !d.audit_active &&
                 !d.qualified_source && d.exchange_filter_idle == 15,
             "real mounted writer, readback, audit, peer isolation or retirement ledger changed");
        for (unsigned s = 0; s < slots.size(); ++s) {
            const auto& x = slots[s];
            const auto& a = audits[s];
            const unsigned own = bad && s == 1 ? 0 : 1;
            const bool did_audit = !failed() || s == 0;
            need(x.aw_count == 1 && x.w_count == 2 && x.b_count == 1 && x.capture_count == 2 &&
                     x.req_count == 2 && x.rsp_count == 2 && x.clean_pay == (failed() && s == 1 ? 1 : 2) &&
                     x.loan_count == own && x.release_take == own && x.release_count == own &&
                     x.b_hold >= 9 && (own ? x.loan_hold >= 8 : x.loan_hold == 0) &&
                     x.scalar_b == unsigned(!failed()) && x.scalar_hold >= (failed() ? 0u : 4u) && x.read_count == 2,
                 "slot lost real host credit, checked release or independent public readback");
            need(a.commands == unsigned(did_audit) && a.receipts == unsigned(did_audit) &&
                     a.issued == (did_audit ? 3u : 0u) && a.paid == a.issued &&
                     a.matches == (did_audit ? (own ? 3u : 1u) : 0u) &&
                     a.receipt_hold == (did_audit ? audit_hold : 0) &&
                     a.blocked_ready_bind == a.receipt_hold && a.pre_b_hold >= 8 &&
                     a.parked == (s == 1 && audit_bad()) && !a.qualified,
                 "audit payments or useful matched prefix disagreed with original retained source and typed result");
        }
        for (unsigned k = 0; k < tickets.size(); ++k) {
            const auto& t = tickets[k];
            if (failed() && k >= first_audit + 2) {
                need(!t.enabled && !t.routed && !t.admitted && !t.native && !t.token &&
                         !t.physical_paid && !t.native_paid && !t.guard_paid,
                     "unprepared B source created external audit debt after original WRITE failure");
                continue;
            }
            need(t.enabled && t.routed && t.admitted && t.native && t.token && t.physical_paid
                     && t.native_paid && t.guard_paid
                     && (!t.is_write || (t.ingress && t.captured && t.writer_paid && t.physical_hold >= (k % 2 ? 9u : 7u)))
                     && (k < first_audit || (t.client == audit_client && t.physical_hold == audit_hold)),
                 "enabled actual guarded/physical ticket was lost or a real held edge was not observed");
        }
    }
"""


def render(raw: bytes) -> tuple[bytes, int]:
    p = Projection(raw)
    edit = p.edit
    edit(OLD, NEW, 4)
    edit("// Observe two resident source reservations on one real serial AXI writer.",
         "// Observe exact audit READ credit in addition to each original resident AXI fill.")
    edit("constexpr unsigned read = 0, write = 1, none = 8;",
         """constexpr unsigned read = 0, write = 1, none = 12;
constexpr unsigned audit_client = 4, first_audit = 8, audit_hold = 8;
constexpr unsigned audit_ok = 0, audit_bad_media = 1, audit_bad_value = 3;""")
    edit("enum class Mode { Mounted, UpperBMediaError, WrongFirst };",
         """enum class Mode { Mounted, UpperBWriteMedia, UpperBAuditMismatch, UpperBAuditReadMedia, WrongFirst };""")
    edit("struct Ticket {",
         """struct AuditSlot {
    unsigned commands = 0, command_cycle = 0, pre_b_hold = 0;
    unsigned issued = 0, paid = 0, matches = 0, paid_status = audit_ok;
    unsigned receipts = 0, receipt_hold = 0, blocked_ready_bind = 0, peer_write_hold = 0;
    bool qualified = false, parked = false;
};
struct Ticket {""")
    edit("    std::array<Ticket, 8> tickets{}; // Four real WRITEs, then four separately requested READs.",
         """    // Four original WRITEs, four public readbacks and four distinct private c4 debts.
    std::array<Ticket, none> tickets{};
    std::array<AuditSlot, 2> audits{};
    Beat mismatched_b{};""")
    edit("    std::optional<unsigned> offered_aw, live_aw;",
         "    std::optional<unsigned> offered_aw, live_aw, audit_offer, audit_live;")
    edit("    unsigned peer_release = 0, failed_peer_release = 0, park_hold = 0, span_denials = 0;",
         """    unsigned peer_release = 0, failed_peer_release = 0, park_hold = 0, span_denials = 0;
    unsigned audit_phy_reads = 0, mismatched_write_backing = 0;""")
    edit("    bool failed() const { return mode == Mode::UpperBMediaError; }",
         "    bool failed() const { return mode == Mode::UpperBWriteMedia; }")
    edit("    void check_policy() {",
         AUDIT_MONITOR + "    void check_policy() {\n        check_audit_state();")
    edit("                need(x.ready_record() && !x.borrowed && !x.releasing && bit(d.fill_bind_valid, s)",
         "                need(x.ready_record() && audits[s].qualified && !x.borrowed && !x.releasing && bit(d.fill_bind_valid, s)")
    edit("                need(!(x.ready_record() && !x.borrowed && !x.releasing && bit(d.fill_bind_valid, s)),",
         """                need(!(x.ready_record() && audits[s].qualified && !x.borrowed && !x.releasing
                       && bit(d.fill_bind_valid, s)),""")
    edit("                need(x.ready_record() && !x.borrowed && !x.loan_count && bit(d.fill_bind_ready & d.fill_bind_valid, s),",
         """                need(x.ready_record() && audits[s].qualified && !x.borrowed && !x.loan_count &&
                         bit(d.fill_bind_ready & d.fill_bind_valid, s),""")
    edit("""                if (s == 0 && slots[1].active && slots[1].b_paid && slots[1].status == media)
                    ++failed_peer_release;
                ++x.release_count;""",
         """                if (s == 0 && slots[1].active && slots[1].b_paid &&
                    (slots[1].status == media || audits[1].parked))
                    ++failed_peer_release;
                need(audits[s].qualified && audits[s].receipts == 1,
                     "actual checked release did not own still-qualified exact audit record");
                audits[s].qualified = false;
                ++x.release_count;""")
    edit("        for (unsigned c = 0; c < 3; ++c) {\n            if (bit(d.bridge_req_valid, c)) {",
         "        for (unsigned c = 0; c <= audit_client; ++c) {\n            if (c == 3) continue;\n            if (bit(d.bridge_req_valid, c)) {")
    edit("                    if (t.enabled && !t.routed && t.addr == addr && t.is_write == (c == 0)) {",
         """                    if (t.enabled && !t.routed && t.addr == addr && t.is_write == (c == 0) &&
                        (j >= first_audit) == (c == audit_client)) {""")
    edit("""                else
                    need(reader && reader->accepted && k / 2 - 2 == reader->slot,
                         "actual guarded READ escaped its independently accepted original AR");""",
         """                else if (c == audit_client) {
                    const unsigned s = (k - first_audit) / 2, half = (k - first_audit) % 2;
                    const auto& a = audits[s];
                    const auto& x = slots[s];
                    const unsigned tag = Byte((x.armed_epoch << 2) | (s << 1) | half);
                    need(audit_live == s && a.commands == 1 && cycle > a.command_cycle &&
                             x.b_paid && x.ready_record() && x.b_count == 1 && !a.qualified &&
                             a.issued == (half ? 1u : 0u) && a.paid == a.issued && a.matches == a.paid &&
                             d.bridge_req_tag[c] == tag && !d.audit_guard_owed,
                         "audit guard offer lost exact previously accepted epoch or used unowned/early upper debt");
                } else
                    need(reader && reader->accepted && k / 2 - 2 == reader->slot,
                         "actual guarded READ escaped its independently accepted original AR");""")
    edit("                    if (t.is_write) ++slots[k / 2].req_count;",
         """                    if (t.is_write) ++slots[k / 2].req_count;
                    if (c == audit_client) audits[(k - first_audit) / 2].issued |= pick((k - first_audit) % 2);""")
    edit("""                         && unpack<64>(d.bridge_rsp_data[c]) == (t.is_write ? Beat{} : t.bytes),
                     "final client receipt lost owned WRITE/READ status or data");""",
         """                         && unpack<64>(d.bridge_rsp_data[c]) == (t.is_write || t.fail ? Beat{} : t.bytes),
                     "final client receipt lost owned WRITE/READ status or data");""")
    edit("""                        ++x.clean_pay;
                    }
                }
            }
        }
        // Both escrows""",
         """                        ++x.clean_pay;
                    }
                } else if (c == audit_client) {
                    const unsigned source = k - first_audit, s = source / 2, half = source % 2;
                    auto& a = audits[s];
                    need(audit_live == s && d.audit_guard_owed && t.physical_paid && a.commands == 1 &&
                             a.issued == (half ? 3u : 1u) && a.paid == (half ? 1u : 0u) && a.matches == a.paid,
                         "an unowned or reordered final c4 return paid selected audit debt");
                    a.paid |= pick(half);
                    if (t.fail || t.bytes != tickets[source].bytes) {
                        need(s == 1 && half == 1 && audit_bad() &&
                                 t.fail == audit_media_error() && (t.bytes != tickets[source].bytes) == audit_mismatch(),
                             "unexpected actual clean-data mismatch/error or compare failure location");
                        a.paid_status = t.fail ? audit_bad_media : audit_bad_value;
                        a.parked = true;
                    } else {
                        a.matches |= pick(half);
                    }
                }
            }
        }
        // Both escrows""")
    edit("            for (unsigned c = 0; c < 8; ++c) if (bit(fired, c)) {",
         "            for (unsigned c = 0; c < 9; ++c) if (bit(fired, c)) {")
    edit("""                         && unpack<64>(d.lane_native_rsp_data[l]) == (t.is_write ? Beat{} : t.bytes),
                     "native return lost previously accepted exact physical token/data/direction/status");""",
         """                         && unpack<64>(d.lane_native_rsp_data[l]) == (t.is_write || t.fail ? Beat{} : t.bytes),
                     "native return lost previously accepted exact physical token/data/direction/status");""")
    edit("""                        need(t.snapshot == t.code, "guarded readback saw wrong modeled original or committed byte/coding");
                        ++phy_reads;""",
         """                        need(t.snapshot == t.code, "guarded readback saw wrong modeled original or committed byte/coding");
                        ++phy_reads;
                        if (k >= first_audit) {
                            const unsigned s = (k - first_audit) / 2;
                            need(t.client == audit_client && audit_live == s && slots[s].b_paid,
                                 "physical audit READ did not originate on its own c4, slot and paid original B");
                            ++audit_phy_reads;
                        }""")
    edit("""                        memory[k] = t.snapshot;
                        ++phy_write_paid;
                    }
                    if (t.fail) {
                        need(failed() && k == 3 && l == 3 && t.is_write && memory[k] == cold[k],
                             "media error did not pay exactly the real matching upper-B WRITE token");
                        ++phy_errors;""",
         """                        if (k == 3 && audit_mismatch()) {
                            // Fail the modeled readback value despite a true clean matching WRITE ACK.
                            // The actual transmitted c0/PHY word remains the original, fully checked above.
                            need(!mismatched_write_backing && t.snapshot == t.code &&
                                     encode(mismatched_b) != t.code && encode(mismatched_b) != cold[k],
                                 "wrong-value scenario aliased the original or cold independent RS codeword");
                            memory[k] = encode(mismatched_b);
                            ++mismatched_write_backing;
                        } else memory[k] = t.snapshot;
                        ++phy_write_paid;
                    }
                    if (t.fail) {
                        const bool writer_failure = failed() && k == 3 && l == 3 && t.is_write && memory[k] == cold[k];
                        const bool audit_failure = audit_media_error() && k == first_audit + 3 && l == 3 &&
                            !t.is_write && t.client == audit_client && audit_live == 1u && slots[1].b_paid &&
                            memory[3] == tickets[3].code && tickets[7].guard_paid;
                        need(writer_failure != audit_failure,
                             "modeled error confused matching upper B upload WRITE with later owned c4 audit READ");
                        ++phy_errors;""")
    edit("        const bool sa = d.scalar_aw_take, sw = d.scalar_w_take, fmt = d.format_take;",
         """        const bool sa = d.scalar_aw_take, sw = d.scalar_w_take, fmt = d.format_take;
        const bool ac = d.audit_cmd_valid && d.audit_cmd_ready;
        sample_audit_command();""")
    edit("        sample_original_returns();\n        d.clk = 1;",
         "        sample_original_returns();\n        sample_audit_result();\n        d.clk = 1;")
    edit("        if (fmt) d.media_format_valid = 0;\n        d.fill_arm_valid &= ~arms;",
         "        if (fmt) d.media_format_valid = 0;\n        if (ac) d.audit_cmd_valid = 0;\n        d.fill_arm_valid &= ~arms;")
    edit("        d.fill_arm_awid = 0;\n        d.foreground_busy_hint",
         """        d.fill_arm_awid = 0;
        d.audit_cmd_valid = d.audit_cmd_slot = d.audit_cmd_source_epoch = d.audit_rsp_ready = 0;
        d.foreground_busy_hint""")
    edit("    }\n\n    void arm_pair() {",
         """        mismatched_b = tickets[3].bytes;
        mismatched_b[17] ^= 0x3c;
        mismatched_b[61] ^= 0x81;
    }

    void arm_pair() {""")
    edit("            t.bytes = failed() && k == 3 ? pattern(0x27 + 19 * k) : tickets[k].bytes;",
         "            t.bytes = backing_bytes(k); // Independent public R, not audit credit.")
    edit("""                 && !d.fill_source_write_paid_mask && !d.fill_source_b_paid && !d.fill_source_prepared && !d.loan_valid,
             "strictly newer A inherited B, prefix, loan or peer ownership");""",
         """                 && !d.fill_source_write_paid_mask && !d.fill_source_b_paid && !d.fill_source_prepared && !d.loan_valid
                 && !d.qualified_source && !d.qualified_epoch && !d.audit_cmd_valid && !d.audit_active,
             "strictly newer A inherited B, prefix, audit qualification, loan or peer ownership");
        d.audit_cmd_slot = 0;
        d.audit_cmd_source_epoch = epoch[0];
        d.eval();
        need(!d.audit_cmd_ready, "old audit epoch regained prospective readiness after real newer arm");""")
    p.replace_band("    void mounted() {\n", "    void wrong_first() {\n", SCENARIO + "\n")
    edit("""        offer_bind_pair();
        d.loan_ready = 3;""",
         """        offer_bind_pair();
        offer_audit(0); // One immutable unaccepted cold audit; do not withdraw it.
        d.loan_ready = 3;""")
    edit("""                 && d.fill_arm_valid == 3 && d.fill_bind_valid == 3 && !d.fill_lease_active
                 && !phy_reads && !phy_writes && !phy_errors && !phy_write_paid""",
         """                 && d.fill_arm_valid == 3 && d.fill_bind_valid == 3 && !d.fill_lease_active &&
                 d.audit_cmd_valid && audit_offer == 0u && !d.audit_cmd_ready && !d.audit_active &&
                 !d.audit_guard_owed && !d.audit_rsp_valid && !d.qualified_source && !d.audit_slot_parked
                 && !phy_reads && !phy_writes && !phy_errors && !phy_write_paid && !audit_phy_reads""")
    edit('                  << " read_while_b_held=" << read_while_b_held',
         '''                  << " read_while_b_held=" << read_while_b_held
                  << " audit_cmd_a=" << audits[0].commands << " audit_cmd_b=" << audits[1].commands
                  << " audit_pre_b_a=" << audits[0].pre_b_hold << " audit_pre_b_b=" << audits[1].pre_b_hold
                  << " audit_rsp_a=" << audits[0].receipts << " audit_rsp_b=" << audits[1].receipts
                  << " audit_issued_a=" << audits[0].issued << " audit_issued_b=" << audits[1].issued
                  << " audit_paid_a=" << audits[0].paid << " audit_paid_b=" << audits[1].paid
                  << " audit_mask_a=" << audits[0].matches << " audit_mask_b=" << audits[1].matches
                  << " audit_prefix_a=" << (bit(audits[0].matches, 1) ? 128 : bit(audits[0].matches, 0) ? 64 : 0)
                  << " audit_prefix_b=" << (bit(audits[1].matches, 1) ? 128 : bit(audits[1].matches, 0) ? 64 : 0)
                  << " audit_status_a=" << audits[0].paid_status << " audit_status_b=" << audits[1].paid_status
                  << " audit_hold_a=" << audits[0].receipt_hold << " audit_hold_b=" << audits[1].receipt_hold
                  << " audit_a_with_peer_phy=" << audits[0].peer_write_hold
                  << " audit_phy_reads=" << audit_phy_reads << " audit_parked_b=" << unsigned(audits[1].parked)
                  << " mismatched_write_backing=" << mismatched_write_backing''')
    edit('            if (arg == "--upper-b-media-error") mode = Mode::UpperBMediaError;',
         '''            if (arg == "--upper-b-write-media-error") mode = Mode::UpperBWriteMedia;
            else if (arg == "--upper-b-audit-mismatch") mode = Mode::UpperBAuditMismatch;
            else if (arg == "--upper-b-audit-read-media-error") mode = Mode::UpperBAuditReadMedia;''')
    return p.end(), len(p.edits)


def main() -> None:
    cli = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    cli.add_argument("source", type=Path, help="exact tracked P104 C++ driver")
    cli.add_argument("output", type=Path, help="fresh projected P111 .cpp file")
    cli.add_argument("--check", action="store_true", help="compare the existing generated output byte-for-byte")
    args = cli.parse_args()
    result, sites = render(args.source.read_bytes())
    if args.check:
        if args.output.read_bytes() != result:
            raise ValueError("existing P111 C++ driver differs from exact projection")
    else:
        with args.output.open("xb") as out:
            out.write(result)
    print(json.dumps({"driver": sha256(result).hexdigest(), "inverse": True, "old": PARENT_SHA256,
                      "replacement_sites": sites}, sort_keys=True))


if __name__ == "__main__":
    main()

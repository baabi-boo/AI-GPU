// SPDX-License-Identifier: Apache-2.0
//
// Assertion-backed unit of the P122 disposal owner. Media-paid and
// abort-paid are the input *edges* to this leaf, not actual media, stock
// cores, or P121 in this test. The separate lower ACK is driven only
// after an observed permitted request, except in directed protocol tests.
#include "VVX_dxa_source_snapshot_disposal_owner.h"

#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <string_view>

namespace {

using Model = VVX_dxa_source_snapshot_disposal_owner;

struct Image {
    unsigned slot;
    std::uint32_t source_epoch;
    std::uint32_t group_epoch;
    std::uint32_t base;
    std::uint32_t end;
};

bool same(const Image& a, const Image& b) {
    return a.slot == b.slot && a.source_epoch == b.source_epoch
        && a.group_epoch == b.group_epoch && a.base == b.base && a.end == b.end;
}

struct Scope {
    Image image;
    std::uint64_t member_seq; // packed HDL [1:0][31:0]: role 2 high, role 0 low.
    std::uint32_t upper() const { return (image.base >> 6) + 1u; }
};

constexpr Scope slot_a{{0u, 0x910204d1u, 0xdea00156u, 0x0011a800u, 0x0011a880u},
                       0xbad013c111720102ull};
// Exercise the successful exact exclusive end, not just an interior window.
constexpr Scope slot_b{{1u, 0x810113efu, 0xfedc2301u, 0x7fffff80u, 0x80000000u},
                       0xe02343770449a98aull};
constexpr unsigned lower_only = 1u;
constexpr unsigned none = 0u;

struct Reply {
    Image image;
    unsigned before;
    unsigned after;
    unsigned status;
};

bool same(const Reply& a, const Reply& b) {
    return same(a.image, b.image) && a.before == b.before && a.after == b.after && a.status == b.status;
}

struct Counts {
    unsigned cases = 0, checks = 0, cycles = 0;
    unsigned media_pulses = 0, abort_pulses = 0, request_transfers = 0, permitted = 0;
    unsigned acks = 0, results = 0, offer_stalls = 0, result_stalls = 0, revoked_samples = 0;

    void add(const Counts& x) {
        cases += x.cases;
        checks += x.checks;
        cycles += x.cycles;
        media_pulses += x.media_pulses;
        abort_pulses += x.abort_pulses;
        request_transfers += x.request_transfers;
        permitted += x.permitted;
        acks += x.acks;
        results += x.results;
        offer_stalls += x.offer_stalls;
        result_stalls += x.result_stalls;
        revoked_samples += x.revoked_samples;
    }
};

struct Edges {
    bool request;
    bool permitted;
    bool ack;
    bool result;
};

VerilatedContext* asserted(VerilatedContext& context) {
    context.threads(1);
    context.assertOn(true);
    return &context;
}

class Harness {
    VerilatedContext context_;
    bool held_offer_ = false, held_result_ = false;
    Image last_offer_{};
    Reply last_result_{};
    unsigned issued_cycle_ = 0, ack_cycle_ = 0;

public:
    Model d{asserted(context_)};
    Counts n;
    const Scope expected;
    const std::string_view name;

    Harness(const Scope& key, std::string_view label) : expected(key), name(label) {
        n.cases = 1;
        d.clk = 0;
        d.reset = 1;
        d.media_error_paid = 0;
        d.media_error_beat = 0;
        d.abort_result_paid = 0;
        d.abort_result_group_epoch = 0;
        d.abort_result_member_seq = 0;
        d.abort_result_status = 0;
        d.scope_live = 0;
        drive_scope(Scope{});
        d.snapshot_valid_mask = 0;
        d.scope_disposal_safe = 0;
        d.transport_fault = 0;
        d.dispose_ready = 0;
        d.dispose_ack_valid = 0;
        drive_ack(Reply{});
        d.result_ready = 0;
        step();
        step();
        d.reset = 0;
        d.scope_live = 1;
        drive_scope(expected);
        d.snapshot_valid_mask = lower_only;
        quiet();
        need(!d.busy && !d.parked && !d.protocol_fault, "known reset state was not idle");
    }

    ~Harness() { d.final(); }

    void need(bool cond, std::string_view reason) {
        ++n.checks;
        if (!cond) {
            throw std::runtime_error(std::string(name) + " cycle " + std::to_string(n.cycles)
                                     + ": " + std::string(reason));
        }
    }

    void settle() { d.eval(); }

    Image offer() const {
        return {d.dispose_slot, d.dispose_source_epoch, d.dispose_group_epoch,
                d.dispose_source_base, d.dispose_source_end};
    }

    Reply receipt() const {
        return {{d.result_slot, d.result_source_epoch, d.result_group_epoch,
                 d.result_source_base, d.result_source_end},
                d.result_before_mask, d.result_after_mask, d.result_status};
    }

    Reply ack_input() const {
        return {{d.dispose_ack_slot, d.dispose_ack_source_epoch, d.dispose_ack_group_epoch,
                 d.dispose_ack_source_base, d.dispose_ack_source_end},
                d.dispose_ack_before_mask, d.dispose_ack_after_mask, d.dispose_ack_status};
    }

    Reply correct() const { return {expected.image, lower_only, none, 0u}; }

    void drive_scope(const Scope& x) {
        d.scope_slot = x.image.slot;
        d.scope_source_epoch = x.image.source_epoch;
        d.scope_group_epoch = x.image.group_epoch;
        d.scope_source_base = x.image.base;
        d.scope_source_end = x.image.end;
        d.scope_member_seq = x.member_seq;
    }

    void drive_ack(const Reply& value) {
        d.dispose_ack_slot = static_cast<std::uint8_t>(value.image.slot);
        d.dispose_ack_source_epoch = value.image.source_epoch;
        d.dispose_ack_group_epoch = value.image.group_epoch;
        d.dispose_ack_source_base = value.image.base;
        d.dispose_ack_source_end = value.image.end;
        d.dispose_ack_before_mask = static_cast<std::uint8_t>(value.before);
        d.dispose_ack_after_mask = static_cast<std::uint8_t>(value.after);
        d.dispose_ack_status = static_cast<std::uint8_t>(value.status);
    }

    Edges step() {
        settle();
        const bool offer_valid = d.dispose_valid, result_valid = d.result_valid;
        const Edges edges{offer_valid && d.dispose_ready,
                          offer_valid && d.dispose_ready && d.dispose_permit,
                          d.dispose_ack_valid && d.dispose_ack_ready,
                          result_valid && d.result_ready};
        if (!d.reset) {
            need(!held_offer_ || (offer_valid && same(offer(), last_offer_)),
                 "old offered tuple changed before its raw handshake");
            need(!held_result_ || (result_valid && same(receipt(), last_result_)),
                 "paid original receipt changed before its public handshake");
            need(!offer_valid || (same(offer(), expected.image) && !result_valid),
                 "presented disposal not the exact selected old scope");
            need(!d.dispose_permit || (offer_valid && d.scope_live && d.scope_disposal_safe
                                      && !d.transport_fault && !d.parked && !d.protocol_fault
                                      && d.snapshot_valid_mask == lower_only),
                 "current permission escaped its independent live boundary");
            need(!d.dispose_ack_ready || d.dispose_ack_valid, "false prospective ACK readiness");
            if (edges.permitted) {
                need(n.media_pulses == 1 && n.abort_pulses == 1 && n.permitted == 0
                     && !d.media_error_paid && !d.abort_result_paid && !edges.ack && !edges.result,
                     "request was not later than two separate earlier paid input edges");
                issued_cycle_ = n.cycles;
            }
            if (edges.ack) {
                need(n.permitted == 1 && n.acks == 0 && n.cycles > issued_cycle_
                     && same(ack_input(), correct()) && d.snapshot_valid_mask == none
                     && !edges.request && !result_valid, "ACK was not a real separately owed exact raw transition");
                ack_cycle_ = n.cycles;
            }
            if (result_valid) {
                need(n.acks == 1 && !edges.ack && n.cycles > ack_cycle_
                     && same(receipt(), correct()) && n.results == 0,
                     "unpaid, old or altered canonical result offered");
            }
            held_offer_ = offer_valid && !d.dispose_ready;
            if (held_offer_) last_offer_ = offer();
            held_result_ = result_valid && !d.result_ready;
            if (held_result_) last_result_ = receipt();
            n.media_pulses += unsigned(d.media_error_paid != 0);
            n.abort_pulses += unsigned(d.abort_result_paid != 0);
            n.request_transfers += unsigned(edges.request);
            n.permitted += unsigned(edges.permitted);
            n.acks += unsigned(edges.ack);
            n.results += unsigned(edges.result);
            n.offer_stalls += unsigned(held_offer_);
            n.result_stalls += unsigned(held_result_);
            n.revoked_samples += unsigned(offer_valid && !d.dispose_permit);
        }
        context_.timeInc(1);
        d.clk = 1;
        d.eval();
        context_.timeInc(1);
        d.clk = 0;
        d.eval();
        ++n.cycles;
        return edges;
    }

    void quiet() {
        settle();
        need(!d.dispose_valid && !d.dispose_permit && !d.dispose_ack_ready && !d.result_valid,
             "unexpected observable disposal, ACK or result");
    }

    void stopped(bool protocol = true) {
        quiet();
        need(d.busy && d.parked && (bool(d.protocol_fault) == protocol),
             "refusal/fault did not settle to its exact terminal");
        need(n.acks == 0 && n.results == 0, "a stopped scope falsely spent a terminal");
    }

    void media(std::uint32_t beat) {
        d.media_error_beat = beat;
        d.media_error_paid = 1;
        step();
        d.media_error_paid = 0;
    }

    void present_abort(const Scope& x, unsigned status = 0u) {
        d.abort_result_group_epoch = x.image.group_epoch;
        d.abort_result_member_seq = x.member_seq;
        d.abort_result_status = static_cast<std::uint8_t>(status);
    }

    void abort(const Scope& x, unsigned status = 0u) {
        present_abort(x, status);
        d.abort_result_paid = 1;
        step();
        d.abort_result_paid = 0;
    }

    void authorized_offer() {
        d.scope_disposal_safe = 0;
        d.dispose_ready = 1;
        media(expected.upper());
        abort(expected);
        quiet();
        step();
        quiet();
        need(d.busy && !d.parked && !d.protocol_fault && n.request_transfers == 0,
             "proofs alone spent disposal before independently safe");
        d.dispose_ready = 0;
        d.scope_disposal_safe = 1;
        quiet();
        step();
        check_offer(true);
    }

    void check_offer(bool permit) {
        settle();
        need(d.dispose_valid && bool(d.dispose_permit) == permit && !d.result_valid
             && !d.dispose_ack_ready && same(offer(), expected.image), "invalid old offer or current permit");
    }

    void issue() {
        d.dispose_ready = 1;
        settle();
        need(d.dispose_valid && d.dispose_permit && !d.result_valid && !d.dispose_ack_ready,
             "missing raw offer at its permitted handshake");
        const auto e = step();
        need(e.request && e.permitted && !e.ack && !e.result && n.request_transfers == 1 && n.permitted == 1,
             "unpaid or repeated exact request");
        d.dispose_ready = 0;
        quiet();
    }

    void receipt_after_old_ack() {
        // Only the external lower boundary is modeled here. Its entry has
        // now transitioned; allow scope_disposal_safe to drop after issue.
        d.scope_disposal_safe = 0;
        drive_ack(correct());
        quiet(); // Without lower VALID, the exact payload spends nothing.
        step();
        d.snapshot_valid_mask = none;
        step(); // Published state changed; still not a paid ACK.
        quiet();
        d.result_ready = 1;
        d.dispose_ack_valid = 1;
        settle();
        need(d.dispose_ack_ready && !d.result_valid && n.acks == 0 && n.results == 0,
             "matching prior request may take now, but result is not a same-edge ACK echo");
        const auto e = step();
        need(e.ack && !e.result && n.acks == 1 && n.results == 0, "bad separated ACK payment");
        d.dispose_ack_valid = 0;
        d.result_ready = 0;
        settle();
        need(d.result_valid && same(receipt(), correct()), "missing later registered original result");
    }

    void paid_result() {
        d.result_ready = 1;
        settle();
        need(d.result_valid && same(receipt(), correct()) && n.results == 0,
             "exact canonical old receipt not present for debit");
        const auto e = step();
        need(e.result && !e.request && !e.ack && n.results == 1, "old held result not paid once");
        quiet();
        need(!d.busy, "per-instance tombstone kept transaction busy");
        step();
        quiet();
        need(n.results == 1, "tombstone minted a repeated result");
    }
};

void normal(Counts& counts, const Scope& key, std::string_view name) {
    Harness h(key, name);
    // Live and safe anchor without either paid edge is not ownership.
    h.d.scope_disposal_safe = 1;
    h.d.dispose_ready = 1;
    h.present_abort(key); // exact continuously shown payload, but no paid edge
    for (unsigned i = 0; i < 3; ++i) {
        h.step();
        h.quiet();
        h.need(!h.d.busy && h.n.abort_pulses == 0 && h.n.media_pulses == 0, "naked readiness minted proof");
    }
    h.d.scope_disposal_safe = 0;
    h.media(key.upper()); // true qualified input can precede current drain/safe
    for (unsigned i = 0; i < 4; ++i) {
        h.d.scope_disposal_safe = 1;
        h.step();
        h.quiet();
        h.need(h.d.busy && !h.d.parked && !h.d.protocol_fault && h.n.abort_pulses == 0,
               "earlier media debt alone cannot authorize disposal");
    }
    h.d.scope_disposal_safe = 0;
    h.abort(key);
    for (unsigned i = 0; i < 5; ++i) {
        h.step();
        h.quiet();
        h.need(h.d.busy && h.n.request_transfers == 0, "READY was mistaken for safe");
    }
    h.d.dispose_ready = 0;
    h.d.scope_disposal_safe = 1;
    h.quiet();
    h.step();
    h.check_offer(true);
    for (unsigned i = 0; i < 6; ++i) {
        h.step();
        h.check_offer(true);
        h.need(h.n.request_transfers == 0, "permit alone spent a lower request");
    }
    h.issue();
    h.receipt_after_old_ack();
    for (unsigned i = 0; i < 7; ++i) {
        h.step();
        h.need(h.d.result_valid && same(h.receipt(), h.correct()) && !h.d.parked && !h.d.protocol_fault,
               "original result changed after clean held ACK");
    }
    h.paid_result();
    // Re-present exactly the obsolete observation with a restored lower
    // mask. This is an adversarial input, not a real selected source reopen.
    h.d.snapshot_valid_mask = lower_only;
    h.d.scope_disposal_safe = 1;
    h.d.dispose_ready = 1;
    h.media(key.upper());
    h.abort(key);
    h.quiet();
    h.need(!h.d.busy && h.d.parked && h.d.protocol_fault
           && h.n.request_transfers == 1 && h.n.permitted == 1 && h.n.acks == 1 && h.n.results == 1,
           "an old matching epoch reopened the existing instance");
    counts.add(h.n);
}

void proof_order(Counts& counts) {
    {
        Harness h(slot_a, "abort before any earlier media");
        h.d.scope_disposal_safe = 1;
        h.d.dispose_ready = 1;
        h.abort(slot_a);
        h.stopped();
        h.media(slot_a.upper());
        h.stopped();
        h.need(h.n.permitted == 0, "later media requalified earlier out-of-order abort");
        counts.add(h.n);
    }
    {
        Harness h(slot_b, "first media and abort on one edge");
        h.d.scope_disposal_safe = 1;
        h.d.dispose_ready = 1;
        h.d.media_error_beat = slot_b.upper();
        h.d.media_error_paid = 1;
        h.present_abort(slot_b);
        h.d.abort_result_paid = 1;
        h.step();
        h.d.media_error_paid = 0;
        h.d.abort_result_paid = 0;
        h.stopped();
        h.need(h.n.permitted == 0, "simultaneous unsequenced paid proofs were accepted");
        counts.add(h.n);
    }
    {
        Harness h(slot_b, "authentic status2 refusal");
        h.media(slot_b.upper());
        h.abort(slot_b, 2u);
        h.stopped(false);
        h.d.scope_disposal_safe = 1;
        h.d.dispose_ready = 1;
        h.step();
        h.stopped(false);
        h.need(h.n.request_transfers == 0, "typed refusal was promoted to disposal");
        counts.add(h.n);
    }
    {
        Harness h(slot_a, "duplicate media before exact abort");
        h.media(slot_a.upper());
        h.media(slot_a.upper());
        h.stopped();
        h.abort(slot_a);
        h.stopped();
        h.need(h.n.permitted == 0, "duplicate observation refreshed a retained proof");
        counts.add(h.n);
    }
}

void bad_media(Counts& totals, std::string_view label, Scope key, std::uint32_t beat,
               unsigned valid_mask = lower_only) {
    Harness h(slot_b, label);
    h.drive_scope(key);
    h.d.snapshot_valid_mask = static_cast<std::uint8_t>(valid_mask);
    h.d.scope_disposal_safe = 1;
    h.d.dispose_ready = 1;
    h.media(beat);
    h.stopped();
    h.need(h.n.media_pulses == 1 && h.n.abort_pulses == 0 && h.n.request_transfers == 0,
           "malformed media shape bought any request");
    totals.add(h.n);
}

void wrong_scope(Counts& totals) {
    bad_media(totals, "lower beat is not the paid upper error", slot_b, slot_b.upper() - 1u);
    bad_media(totals, "mask11 is not one surviving lower snapshot", slot_b, slot_b.upper(), 3u);
    bad_media(totals, "mask00 is not one surviving lower snapshot", slot_b, slot_b.upper(), 0u);
    auto x = slot_b;
    x.image.base -= 0x40u;
    x.image.end -= 0x40u;
    bad_media(totals, "64-byte alignment alone not a 128-byte base", x, x.upper());
    x = slot_b;
    x.image.base = 0x80000000u;
    x.image.end = 0x80000080u;
    bad_media(totals, "above checked low-half aperture", x, x.upper());
    x = slot_b;
    x.image.base = 0xffffff80u;
    x.image.end = 0;
    bad_media(totals, "wrapped high 33-bit source end", x, x.upper());
    x = slot_b;
    x.image.end -= 64u;
    bad_media(totals, "wrong exclusive endpoint", x, x.upper());
    x = slot_b;
    x.image.source_epoch = 0;
    bad_media(totals, "zero source epoch", x, x.upper());
    x = slot_b;
    x.image.group_epoch = 0;
    bad_media(totals, "zero execution group epoch", x, x.upper());
    x = slot_b;
    x.member_seq = 0x0449a98a0449a98aull;
    bad_media(totals, "aliased physical role sequence words", x, x.upper());

    const char* cases[] = {"wrong full abort group epoch", "incorrect role0 high sequence bit",
                           "incorrect role2 high sequence bit", "changed live slot before abort",
                           "changed live source epoch before abort", "changed live mask before grant"};
    for (unsigned index = 0; index < 6; ++index) {
        Harness h(slot_b, cases[index]);
        h.media(slot_b.upper());
        auto wrong = slot_b;
        h.d.scope_disposal_safe = 1;
        h.d.dispose_ready = 1;
        switch (index) {
        case 0: wrong.image.group_epoch ^= 0x80000000u; break;
        case 1: wrong.member_seq ^= 0x0000000080000000ull; break;
        case 2: wrong.member_seq ^= 0x8000000000000000ull; break;
        case 3: h.d.scope_slot = 0; break;
        case 4: h.d.scope_source_epoch ^= 0x80000000u; break;
        default: h.d.snapshot_valid_mask = 2u; break;
        }
        h.abort(wrong);
        h.stopped();
        h.need(h.n.request_transfers == 0 && h.n.permitted == 0, "foreign scope spent original proof");
        totals.add(h.n);
    }
}

void permit_loss(Counts& totals) {
    const char* cases[] = {"current safe revoked while held", "transport fault on would-be issue edge",
                           "foreign scope while old exact offer held"};
    for (unsigned index = 0; index < 3; ++index) {
        Harness h(slot_b, cases[index]);
        h.authorized_offer();
        h.step(); // Establish one sampled stable offered scope.
        h.check_offer(true);
        if (index == 0) h.d.scope_disposal_safe = 0;
        if (index == 1) {
            h.d.transport_fault = 1;
            h.d.dispose_ready = 1;
        }
        if (index == 2) h.drive_scope(slot_a);
        h.check_offer(false);
        h.need(!h.d.parked && !h.d.protocol_fault, "current fault did not independently remove permit first");
        const auto e = h.step();
        h.need(e.request == (index == 1) && !e.permitted && !e.ack && !e.result,
               "raw handshake cannot spend a revoked mutation");
        if (index != 1) {
            h.check_offer(false);
            h.need(h.d.parked && h.d.protocol_fault && h.n.request_transfers == 0,
                   "held revoked offer disappeared or spent without READY");
            h.d.scope_disposal_safe = 1;
            h.drive_scope(slot_b);
            h.step();
            h.check_offer(false);
            h.d.dispose_ready = 1;
            const auto old = h.step();
            h.need(old.request && !old.permitted, "recovered inputs upgraded an originally revoked offer");
        }
        h.stopped();
        h.need(h.n.request_transfers == 1 && h.n.permitted == 0 && h.n.acks == 0 && h.n.results == 0,
               "late safety error was not separated from owed raw offer settlement");
        totals.add(h.n);
    }
}

void bad_ack(Counts& totals) {
    {
        Harness h(slot_a, "exact-looking ACK before any issued offer");
        h.authorized_offer();
        h.step();
        h.d.dispose_ready = 1;
        h.drive_ack(h.correct());
        h.d.dispose_ack_valid = 1;
        h.check_offer(false);
        const auto e = h.step();
        h.need(e.request && !e.permitted && !e.ack && !e.result,
               "premature ACK spent an older still-unpermitted offer");
        h.stopped();
        h.need(h.n.permitted == 0 && h.n.acks == 0, "early ACK created its own debt");
        totals.add(h.n);
    }
    const char* cases[] = {"foreign ACK physical slot", "foreign ACK full source epoch",
                           "foreign ACK full group epoch", "foreign ACK base",
                           "foreign ACK end", "invalid reported before mask",
                           "invalid reported after mask", "unexpected ACK refusal status",
                           "ACK claims disposal before actual published mask",
                           "exact-looking old ACK after selected scope loses live sequence"};
    for (unsigned index = 0; index < 10; ++index) {
        Harness h(slot_b, cases[index]);
        h.authorized_offer();
        h.issue();
        auto ack = h.correct();
        switch (index) {
        case 0: ack.image.slot ^= 1u; break;
        case 1: ack.image.source_epoch ^= 0x80000000u; break;
        case 2: ack.image.group_epoch ^= 0x80000000u; break;
        case 3: ack.image.base ^= 0x00000100u; break;
        case 4: ack.image.end ^= 0x00000100u; break;
        case 5: ack.before = 3u; break;
        case 6: ack.after = 2u; break;
        case 7: ack.status = 1u; break;
        default: break;
        }
        h.d.snapshot_valid_mask = index == 8 ? lower_only : none;
        h.d.scope_disposal_safe = 0;
        if (index == 9) h.d.scope_member_seq ^= 0x8000000000000000ull;
        h.drive_ack(ack);
        h.d.dispose_ack_valid = 1;
        h.d.result_ready = 1;
        h.quiet();
        h.need(!h.d.parked && !h.d.protocol_fault, "preedge refusal was confused with sticky fault");
        h.step();
        h.stopped();
        // Lower head was refused. Keep VALID and every payload field
        // immutable; later satisfying an independent input is no rescue.
        h.d.snapshot_valid_mask = none;
        h.d.scope_disposal_safe = 1;
        if (index == 9) h.drive_scope(slot_b);
        for (unsigned i = 0; i < 3; ++i) {
            h.need(h.d.dispose_ack_valid && same(ack, h.ack_input()), "invalid lower head was replaced");
            h.step();
            h.stopped();
        }
        h.need(h.n.request_transfers == 1 && h.n.permitted == 1 && h.n.acks == 0 && h.n.results == 0,
               "foreign, malformed or unpaid-mask ACK spent an original true debt");
        totals.add(h.n);
    }
}

void held_result_fault(Counts& totals) {
    Harness h(slot_b, "late transport fault cannot revoke prior original receipt");
    h.authorized_offer();
    h.issue();
    h.receipt_after_old_ack();
    h.step();
    h.d.transport_fault = 1;
    h.settle();
    h.need(h.d.result_valid && same(h.receipt(), h.correct()) && !h.d.parked && !h.d.protocol_fault,
           "new fault immediately retracted a prior registered result");
    for (unsigned i = 0; i < 4; ++i) {
        h.step();
        h.need(h.d.parked && h.d.protocol_fault && h.d.result_valid && same(h.receipt(), h.correct())
               && !h.d.dispose_valid && !h.d.dispose_permit && !h.d.dispose_ack_ready,
               "faulted old receipt not immutable and independent of safety/ACK readiness");
    }
    h.paid_result();
    h.need(h.d.parked && h.d.protocol_fault && h.n.permitted == 1 && h.n.acks == 1 && h.n.results == 1,
           "paying the old held result cleared fault or created a new debt");
    totals.add(h.n);
}

} // namespace

int main(int argc, char** argv) {
    try {
        const std::string_view mode = argc == 1 ? "default" : argv[1];
        Counts n;
        std::string_view label;
        if (argc > 2) throw std::runtime_error("expected at most one directed unit case selector");
        if (mode == "default" && argc == 1) {
            label = "default";
            normal(n, slot_a, "slot A exact old modeled receipts");
            normal(n, slot_b, "slot B exact low-half exclusive end");
        } else if (mode == "--proof-order") {
            label = "proof_order";
            proof_order(n);
        } else if (mode == "--wrong-scope") {
            label = "wrong_scope";
            wrong_scope(n);
        } else if (mode == "--permit-loss") {
            label = "permit_loss";
            permit_loss(n);
        } else if (mode == "--bad-ack") {
            label = "bad_ack";
            bad_ack(n);
        } else if (mode == "--held-result") {
            label = "held_result";
            held_result_fault(n);
        } else {
            throw std::runtime_error("unknown directed unit case selector");
        }
        std::cout << "PASS dxa_source_snapshot_disposal_owner_" << label
                  << " checks=" << n.checks << " cycles=" << n.cycles << " cases=" << n.cases
                  << " media_pulses=" << n.media_pulses << " abort_pulses=" << n.abort_pulses
                  << " request_transfers=" << n.request_transfers << " permitted=" << n.permitted
                  << " acks=" << n.acks << " results=" << n.results << " offer_stalls=" << n.offer_stalls
                  << " result_stalls=" << n.result_stalls << " revoked_samples=" << n.revoked_samples << '\n';
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "FAIL dxa_source_snapshot_disposal_owner: " << e.what() << '\n';
        return 1;
    }
}

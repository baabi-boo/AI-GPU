// SPDX-License-Identifier: Apache-2.0
//
// Isolated abort-settlement owner with modeled authentic-shaped failed
// group, per-role result, and endpoint channels. No stock endpoint, group
// retire, source lease or LMEM is instantiated by this test.

#include "VVX_dxa_stock_abort_retire_owner.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>

namespace {
using Top = VVX_dxa_stock_abort_retire_owner;
constexpr unsigned Hold = 8, Short = 3, Two = 3, Roles = 5;
constexpr unsigned Slots = 3u | (5u << 5);
constexpr uint64_t pair(uint32_t a, uint32_t b) { return uint64_t(a) | (uint64_t(b) << 32); }
constexpr unsigned lane(uint64_t raw, unsigned i, unsigned width) {
    return unsigned((raw >> (i * width)) & ((uint64_t(1) << width) - 1));
}
constexpr uint64_t put(uint64_t raw, unsigned i, unsigned width, unsigned value) {
    const uint64_t mask = (uint64_t(1) << width) - 1;
    const unsigned off = i * width;
    return (raw & ~(mask << off)) | ((uint64_t(value) & mask) << off);
}

enum class State { Idle, Collect, Offer, Wait, Result };
enum class Mode { Directed, LateFence, EarlyAck, Partial, WrongAck, WrongRole, DiscardNo, EndpointNo };
enum class AKind { Good, Refused, Partial, Foreign };
enum Status : unsigned { Aborted = 0, BadGroup = 1, DiscardRefused = 2, EndpointRefused = 3 };

struct Ticket {
    uint32_t epoch;
    uint64_t seq;
    unsigned slots, phase;
    bool operator==(const Ticket& b) const {
        return epoch == b.epoch && seq == b.seq && slots == b.slots && phase == b.phase;
    }
};
struct Group {
    Ticket t;
    uint64_t bytes;
    unsigned projected = Two, kinds = 3u | (3u << 3), status = 0x0303;
    bool succeeded = false;
};
struct Disc {
    uint32_t epoch, seq, bytes;
    unsigned role, slot, phase, status;
    bool operator==(const Disc& d) const {
        return epoch == d.epoch && seq == d.seq && bytes == d.bytes && role == d.role
            && slot == d.slot && phase == d.phase && status == d.status;
    }
};
struct Ack {
    Ticket t;
    unsigned mask, status;
    bool no_legacy;
};
struct Intake {
    Group g;
    bool bad;
};

const Group first{{0x83045137u, pair(0x91304103u, 0x84519730u), Slots, 1},
                  pair(0x13482120u, 0xfa199531u)};
const Group next{{0x92062148u, pair(0xa1404161u, 0xb5481981u), Slots, 2},
                 pair(0xf52ee044u, 0x91822596u)};
const Group far{{0xf1234199u, pair(0xe124a188u, 0xf9012788u), Slots, 0},
                pair(0x21113000u, 0xc3e25e10u)};

struct Count {
    unsigned cycles = 0, checks = 0, groups = 0, books = 0, local_bad = 0;
    std::array<unsigned, 2> paid{}, good{};
    unsigned one_paid_hold = 0, both_safe_gap = 0, presented_hold = 0, fenced_hold = 0;
    unsigned issued = 0, settle_gap = 0, ack_good = 0, ack_no = 0, ack_bad = 0;
    unsigned lower_no = 0, lower_bad = 0, result = 0, result_hold = 0, next_hold = 0;
};

class Bench {
public:
    explicit Bench(VerilatedContext& ctx);
    void phase(const char* why) { phase_ = why; }
    void queue(Group g, bool bad = false);
    void admit();
    void local(Group g);
    void seal(Ticket t, unsigned mask);
    void offer_receipts(unsigned mask, unsigned refusal_mask = 0, bool wrong_role = false);
    void pay_receipts(unsigned mask, unsigned refusal_mask = 0);
    void wait_collect(unsigned n);
    void wait_offer();
    void hold_offer();
    void desire(bool yes) { desire_ = yes; }
    void fenced(unsigned n = Hold);
    void issue();
    void wait_terminal();
    void present_ack(AKind kind);
    void pay_ack();
    void hold_fault(unsigned n = Hold);
    void take(unsigned n);
    void finish(Mode mode);

private:
    using OptDisc = std::optional<Disc>;
    void need(bool good, const char* why) {
        ++n_.checks;
        if (!good)
            throw std::runtime_error(std::string(phase_) + " c" + std::to_string(n_.cycles) + ": " + why);
    }

    void eval() { d_.clk = 0; d_.eval(); }
    void step();
    void monitor();
    unsigned visible_disc() const;
    Disc pull_disc(unsigned i) const;
    Disc expected_disc(unsigned i, unsigned status) const;
    Ticket abort_ticket() const;
    Ticket result_ticket() const;
    Ticket ack_ticket() const;
    unsigned exact_endpoints() const;

    Top d_;
    State state_ = State::Idle;
    Count n_;
    const char* phase_ = "reset";
    std::optional<Intake> waiting_;
    std::optional<Group> owned_;
    std::array<OptDisc, 2> ds_{};
    std::optional<Ticket> issued_;
    std::optional<Ack> ack_;
    std::optional<Status> result_;
    unsigned did_pay_ = 0, did_succeed_ = 0;
    bool parked_ = false, protocol_ = false, desire_ = false;
};

Bench::Bench(VerilatedContext& ctx) : d_(&ctx) {
    d_.reset = 1;
    d_.failure_valid = 0;
    d_.failure_group_epoch = d_.failure_member_seq = d_.failure_bar_slot = d_.failure_bar_phase = 0;
    d_.failure_group_succeeded = d_.failure_member_projected = d_.failure_member_kind = 0;
    d_.failure_member_status = d_.failure_member_bytes = 0;
    d_.discard_result_valid = 0;
    d_.discard_result_group_epoch = d_.discard_result_role = d_.discard_result_member_seq = 0;
    d_.discard_result_bar_slot = d_.discard_result_bar_phase = d_.discard_result_member_bytes = 0;
    d_.discard_result_status = 0;
    d_.endpoint_safe = d_.endpoint_group_epoch = d_.endpoint_member_seq = d_.endpoint_bar_slot = 0;
    d_.endpoint_bar_phase = d_.transport_fault = 0;
    d_.abort_ready = 0;
    d_.abort_ack_valid = d_.abort_ack_group_epoch = d_.abort_ack_member_seq = d_.abort_ack_bar_slot = 0;
    d_.abort_ack_bar_phase = d_.abort_ack_applied_mask = d_.abort_ack_status = d_.abort_ack_no_legacy_effects = 0;
    d_.result_ready = 0;
    for (unsigned i = 0; i < 3; ++i)
        step();
    d_.reset = 0;
    step();
    need(d_.configuration_ok && d_.failure_ready && !d_.busy,
         "real isolated coordinator did not open after synchronous reset");
}

unsigned Bench::visible_disc() const {
    return unsigned(ds_[0].has_value()) | (unsigned(ds_[1].has_value()) << 1);
}
Disc Bench::pull_disc(unsigned r) const {
    return {lane(d_.discard_result_group_epoch, r, 32), lane(d_.discard_result_member_seq, r, 32),
            lane(d_.discard_result_member_bytes, r, 32), lane(d_.discard_result_role, r, 2),
            lane(d_.discard_result_bar_slot, r, 5), lane(d_.discard_result_bar_phase, r, 1),
            lane(d_.discard_result_status, r, 2)};
}
Disc Bench::expected_disc(unsigned r, unsigned status) const {
    const auto& g = *owned_;
    return {g.t.epoch, lane(g.t.seq, r, 32), lane(g.bytes, r, 32), 2 * r,
            lane(g.t.slots, r, 5), lane(g.t.phase, r, 1), status};
}
Ticket Bench::abort_ticket() const {
    return {d_.abort_group_epoch, d_.abort_member_seq, d_.abort_bar_slot, d_.abort_bar_phase};
}
Ticket Bench::result_ticket() const {
    return {d_.result_group_epoch, d_.result_member_seq, d_.result_bar_slot, d_.result_bar_phase};
}
Ticket Bench::ack_ticket() const {
    return {d_.abort_ack_group_epoch, d_.abort_ack_member_seq, d_.abort_ack_bar_slot, d_.abort_ack_bar_phase};
}
unsigned Bench::exact_endpoints() const {
    unsigned mask = 0;
    if (owned_) {
        const auto& t = owned_->t;
        for (unsigned r = 0; r < 2; ++r) {
            if (lane(d_.endpoint_group_epoch, r, 32) == t.epoch
                && lane(d_.endpoint_member_seq, r, 32) == lane(t.seq, r, 32)
                && lane(d_.endpoint_bar_slot, r, 5) == lane(t.slots, r, 5)
                && lane(d_.endpoint_bar_phase, r, 1) == lane(t.phase, r, 1))
                mask |= 1u << r;
        }
    }
    return mask;
}

void Bench::step() {
    eval();
    // A compliant modeled common endpoint gates its willingness with the
    // currently observed permit. The independent monitor checks permit before
    // treating this (or any visible head) as an actual transfer.
    d_.abort_ready = desire_ && d_.abort_permit;
    eval();
    if (!d_.reset) {
        monitor();
    } else {
        need(!d_.failure_ready && !d_.discard_result_ready && !d_.abort_ack_ready && !d_.abort_valid
             && !d_.abort_permit && !d_.result_valid && !d_.busy && !d_.parked && !d_.protocol_fault,
             "reset left a false original, per-role or downstream credit");
    }
    d_.clk = 1;
    d_.eval();
    eval();
    ++n_.cycles;
}

void Bench::monitor() {
    const bool offered = state_ == State::Offer;
    const bool collecting = state_ == State::Collect;
    const bool terminal = state_ == State::Result;
    const bool idle = state_ == State::Idle;
    const unsigned safe = d_.endpoint_safe & Two, exact = exact_endpoints();
    const bool live = (safe & exact) == Two;
    const bool live_fault = d_.transport_fault || ((collecting || offered) && (safe & ~exact))
        || (offered && !live);
    const unsigned visible = visible_disc();
    unsigned hits = 0;
    for (unsigned r = 0; r < 2; ++r) {
        if (ds_[r]) {
            const auto& x = *ds_[r];
            need(pull_disc(r) == x, "P120-side BFM changed its held original per-role record");
            if (collecting && !(did_pay_ & (1u << r)) && x == expected_disc(r, x.status))
                hits |= 1u << r;
        }
    }
    const unsigned malformed_disc = visible & ~hits;
    const bool success_ack = ack_ && ack_->status == 0 && ack_->mask == Roles && ack_->no_legacy;
    const bool refusal_ack = ack_ && ack_->status == 1 && ack_->mask == 0 && ack_->no_legacy;
    const bool pay_ack = state_ == State::Wait && !parked_ && !live_fault && !malformed_disc
        && owned_ && ack_ && ack_->t == owned_->t && (success_ack || refusal_ack);
    const bool bad_ack = ack_ && !pay_ack;
    const bool bad_now = live_fault || malformed_disc || bad_ack;
    const bool head_ready = idle && !parked_ && !d_.transport_fault && !visible && !ack_;
    const bool permit = offered && !parked_ && !bad_now && live;
    const unsigned pay_disc = parked_ || live_fault ? 0 : hits;

    need(d_.configuration_ok && bool(d_.busy) == !idle && bool(d_.parked) == parked_
         && bool(d_.protocol_fault) == protocol_ && bool(owned_) == !idle,
         "real coordinator state or distinction between exact refusal and protocol fault wrong");
    need(bool(d_.failure_ready) == head_ready && bool(d_.failure_valid) == bool(waiting_),
         "fresh group intake bypassed older scope, held result or closed eligibility");
    need(d_.discard_result_valid == visible && d_.discard_result_ready == pay_disc,
         "wrong, duplicate or unowned physical-role terminal was paid, or an exact one refused");
    need(bool(d_.abort_valid) == offered && bool(d_.abort_permit) == permit
         && bool(d_.abort_ready) == (desire_ && permit),
         "abort offer was retracted, launched early, permitted with a stale fence, or forged an acceptance");
    need(bool(d_.abort_ack_valid) == bool(ack_) && bool(d_.abort_ack_ready) == pay_ack,
         "abort ACK spent early, partial, unrelated, or unearned lower credit");
    need(bool(d_.result_valid) == terminal, "coordinator exposed a result without earned maintenance settlement");
    if (waiting_) {
        const auto& g = waiting_->g;
        need(g.t == Ticket{d_.failure_group_epoch, d_.failure_member_seq, d_.failure_bar_slot, d_.failure_bar_phase}
             && d_.failure_member_bytes == g.bytes && bool(d_.failure_group_succeeded) == g.succeeded
             && d_.failure_member_projected == g.projected && d_.failure_member_kind == g.kinds
             && d_.failure_member_status == g.status,
             "upstream BFM changed an original immutable offered failure group");
        if (!head_ready)
            ++n_.next_hold;
    }
    if (offered) {
        need(owned_ && did_pay_ == Two && did_succeed_ == Two && abort_ticket() == owned_->t
             && d_.abort_role_mask == Roles && !issued_,
             "actual held abort did not represent original full role0/2 identity and separately paid discards");
        if (!d_.abort_ready) {
            ++n_.presented_hold;
            n_.fenced_hold += unsigned(!permit);
        }
    }
    if (terminal) {
        need(owned_ && result_ && result_ticket() == owned_->t
             && d_.result_member_bytes == owned_->bytes && d_.result_status == *result_,
             "held earned receipt rewrote full original identity/counts or typed settlement status");
        if (!d_.result_ready)
            ++n_.result_hold;
    }
    if (ack_) {
        need(ack_ticket() == ack_->t && d_.abort_ack_applied_mask == ack_->mask
             && d_.abort_ack_status == ack_->status && bool(d_.abort_ack_no_legacy_effects) == ack_->no_legacy,
             "downstream BFM did not hold the exact independent ACK packet");
    }

    if (collecting && (did_succeed_ == 1 || did_succeed_ == 2) && !visible)
        ++n_.one_paid_hold;
    if (collecting && did_succeed_ == Two && !live && !bad_now)
        ++n_.both_safe_gap;
    if (state_ == State::Wait && !ack_)
        ++n_.settle_gap;
    n_.lower_bad += unsigned(bool(malformed_disc));
    n_.ack_bad += unsigned(bad_ack);
    if (bad_now)
        parked_ = protocol_ = true;

    if (head_ready && waiting_) {
        owned_ = waiting_->g;
        did_pay_ = did_succeed_ = 0;
        ++n_.groups;
        if (waiting_->bad) {
            result_ = BadGroup;
            state_ = State::Result;
            ++n_.local_bad;
        } else {
            ++n_.books;
            state_ = State::Collect;
        }
        waiting_.reset();
    } else if (collecting) {
        const bool launch = did_succeed_ == Two && live && !parked_ && !bad_now;
        bool denied = false;
        for (unsigned r = 0; r < 2; ++r) {
            const unsigned bit = 1u << r;
            if (!(pay_disc & bit))
                continue;
            ++n_.paid[r];
            did_pay_ |= bit;
            if (!ds_[r]->status) {
                ++n_.good[r];
                did_succeed_ |= bit;
            } else {
                denied = true;
                ++n_.lower_no;
            }
            ds_[r].reset();
        }
        if (denied) {
            parked_ = true;
            result_ = DiscardRefused;
            state_ = State::Result;
        } else if (launch) {
            state_ = State::Offer;
        }
    } else if (offered && d_.abort_ready) {
        need(permit && owned_ && !issued_, "compliant modeled endpoints must share one authorized issue");
        issued_ = abort_ticket();
        state_ = State::Wait;
        ++n_.issued;
    } else if (pay_ack) {
        need(issued_ && ack_ && *issued_ == ack_->t,
             "genuine ACK did not match an actual earlier atomic two-role issue");
        result_ = success_ack ? Aborted : EndpointRefused;
        if (refusal_ack)
            parked_ = true;
        n_.ack_good += unsigned(success_ack);
        n_.ack_no += unsigned(refusal_ack);
        state_ = State::Result;
    } else if (terminal && d_.result_ready) {
        ++n_.result;
        state_ = State::Idle;
        result_.reset();
        owned_.reset();
        issued_.reset();
    }
}

void Bench::queue(Group g, bool bad) {
    need(!waiting_ && !d_.failure_valid, "fixture replaced a still-offered group");
    waiting_ = Intake{g, bad};
    d_.failure_group_epoch = g.t.epoch;
    d_.failure_member_seq = g.t.seq;
    d_.failure_bar_slot = g.t.slots;
    d_.failure_bar_phase = g.t.phase;
    d_.failure_member_bytes = g.bytes;
    d_.failure_member_projected = g.projected;
    d_.failure_member_kind = g.kinds;
    d_.failure_member_status = g.status;
    d_.failure_group_succeeded = g.succeeded;
    d_.failure_valid = 1;
    eval();
}

void Bench::admit() {
    need(state_ == State::Idle && waiting_ && !parked_ && d_.failure_ready,
         "fixture attempted group intake before genuine opening");
    step();
    need(owned_ && !waiting_ && state_ != State::Idle, "group missed actual uptake");
    d_.failure_valid = 0;
    eval();
}

void Bench::local(Group g) {
    queue(g, true);
    admit();
    take(Short);
}

void Bench::seal(Ticket t, unsigned mask) {
    d_.endpoint_group_epoch = pair(t.epoch, t.epoch);
    d_.endpoint_member_seq = t.seq;
    d_.endpoint_bar_slot = t.slots;
    d_.endpoint_bar_phase = t.phase;
    d_.endpoint_safe = mask;
    eval();
}

void Bench::offer_receipts(unsigned mask, unsigned refusal_mask, bool wrong_role) {
    need(owned_ && state_ == State::Collect && !parked_ && !visible_disc() && mask && !(mask & ~Two),
         "fixture set an unowned per-role discard result");
    for (unsigned r = 0; r < 2; ++r) {
        const unsigned bit = 1u << r;
        if (!(mask & bit))
            continue;
        auto t = expected_disc(r, refusal_mask & bit ? 3 : 0);
        if (wrong_role && r == 1)
            t.role = 1; // Only this physical role tag differs from the genuine slot-1 tuple.
        ds_[r] = t;
        d_.discard_result_group_epoch = put(d_.discard_result_group_epoch, r, 32, t.epoch);
        d_.discard_result_member_seq = put(d_.discard_result_member_seq, r, 32, t.seq);
        d_.discard_result_member_bytes = put(d_.discard_result_member_bytes, r, 32, t.bytes);
        d_.discard_result_role = put(d_.discard_result_role, r, 2, t.role);
        d_.discard_result_bar_slot = put(d_.discard_result_bar_slot, r, 5, t.slot);
        d_.discard_result_bar_phase = put(d_.discard_result_bar_phase, r, 1, t.phase);
        d_.discard_result_status = put(d_.discard_result_status, r, 2, t.status);
    }
    d_.discard_result_valid = mask;
    eval();
}

void Bench::pay_receipts(unsigned mask, unsigned refusal_mask) {
    offer_receipts(mask, refusal_mask);
    need(d_.discard_result_ready == mask && !d_.abort_valid && !d_.abort_permit && !d_.result_valid,
         "original well-formed role terminal was not independently offered before any abort");
    step();
    need(!visible_disc() && !d_.abort_valid,
         "actual per-role receipt is unsettled or allowed same-edge abort booking");
    d_.discard_result_valid = 0;
    eval();
}

void Bench::wait_collect(unsigned n) {
    need(state_ == State::Collect && !visible_disc(), "test did not expose a real outstanding independent gate");
    for (unsigned i = 0; i < n; ++i)
        step();
    need(state_ == State::Collect && !d_.abort_valid && !d_.result_valid,
         "live exact seals or older dual successful receipts were not required");
}

void Bench::wait_offer() {
    need(state_ == State::Collect && did_succeed_ == Two && !d_.abort_valid,
         "fixture did not wait for both true independent payments before asking for an abort offer");
    step();
    need(state_ == State::Offer && d_.abort_valid && d_.abort_permit,
         "fully settled live roles did not produce a distinct registered permitted offer");
}

void Bench::hold_offer() {
    need(state_ == State::Offer && !desire_ && d_.abort_valid && d_.abort_permit && !d_.abort_ready,
         "fixture did not hold an actual original permitted outward abort");
    for (unsigned i = 0; i < Hold; ++i)
        step();
}

void Bench::fenced(unsigned n) {
    need(state_ == State::Offer && desire_ && d_.abort_valid && !d_.abort_permit,
         "cross-cycle early ACK or revoked seal did not fence existing held VALID");
    for (unsigned i = 0; i < n; ++i)
        step();
    need(!issued_ && d_.abort_valid && !d_.abort_ready && !d_.abort_permit
         && d_.parked && d_.protocol_fault && !d_.result_valid,
         "a permanently fenced original offer was retracted or consumed");
}

void Bench::issue() {
    need(state_ == State::Offer && !issued_ && !ack_ && d_.abort_valid && d_.abort_permit,
         "fixture tried to issue outside exact both-role authority");
    desire_ = true;
    step();
    desire_ = false;
    need(state_ == State::Wait && issued_ && !d_.abort_valid && !d_.result_valid,
         "actual modeled endpoint edge failed to own one original two-role abort");
}

void Bench::wait_terminal() {
    need(state_ == State::Wait && issued_ && !ack_, "fixture delayed a response for a nonexistent issue");
    for (unsigned i = 0; i < Hold; ++i)
        step();
}

void Bench::present_ack(AKind kind) {
    need(owned_ && !ack_ && !d_.abort_ack_valid, "fixture replaced an already held abort ACK");
    if (state_ == State::Offer) {
        need(kind == AKind::Good && !issued_ && d_.abort_valid && !d_.abort_ready,
             "early ACK probe was not otherwise exact for the held, unissued ticket");
        ack_ = Ack{abort_ticket(), Roles, 0, true};
    } else {
        need(state_ == State::Wait && issued_, "fixture offered a response without actual lower issue");
        ack_ = Ack{*issued_, kind == AKind::Refused ? 0u : kind == AKind::Partial ? 1u : Roles,
                   kind == AKind::Refused ? 1u : 0u, true};
        if (kind == AKind::Foreign)
            ack_->t.seq ^= uint64_t(0x01000000u) << 32;
    }
    d_.abort_ack_group_epoch = ack_->t.epoch;
    d_.abort_ack_member_seq = ack_->t.seq;
    d_.abort_ack_bar_slot = ack_->t.slots;
    d_.abort_ack_bar_phase = ack_->t.phase;
    d_.abort_ack_applied_mask = ack_->mask;
    d_.abort_ack_status = ack_->status;
    d_.abort_ack_no_legacy_effects = ack_->no_legacy;
    d_.abort_ack_valid = 1;
    eval();
}

void Bench::pay_ack() {
    need(state_ == State::Wait && issued_ && ack_ && d_.abort_ack_valid && d_.abort_ack_ready
         && !d_.abort_valid && !d_.result_valid,
         "exact lower ACK was not a distinct earned terminal after issue");
    step();
    ack_.reset();
    d_.abort_ack_valid = 0;
    eval();
    need(state_ == State::Result && d_.result_valid, "accepted original abort ACK did not produce held result");
}

void Bench::hold_fault(unsigned n) {
    need(waiting_ && d_.failure_valid && !d_.failure_ready && !d_.result_valid, "no real fresh offered group at the fence");
    for (unsigned i = 0; i < n; ++i)
        step();
    need(d_.parked && !d_.failure_ready && !d_.result_valid && !d_.abort_ack_ready,
         "observed fault or exact refusal donated result, fresh ownership or lower credit");
}

void Bench::take(unsigned n) {
    need(state_ == State::Result && d_.result_valid && !d_.result_ready && owned_,
         "fixture tried to hold absent private result");
    for (unsigned i = 0; i < n; ++i)
        step();
    d_.result_ready = 1;
    step();
    d_.result_ready = 0;
    eval();
    need(state_ == State::Idle && !owned_ && !d_.result_valid, "old original result did not retire exactly once");
}

void Bench::finish(Mode mode) {
    const bool positive = mode == Mode::Directed;
    const bool role_bad = mode == Mode::WrongRole, is_lower_no = mode == Mode::DiscardNo;
    const bool is_ep_no = mode == Mode::EndpointNo, early = mode == Mode::EarlyAck, late = mode == Mode::LateFence;
    const bool bad_after = mode == Mode::Partial || mode == Mode::WrongAck;
    const bool known_no = is_lower_no || is_ep_no, malformed = !positive && !known_no;
    const bool offer_stuck = early || late;
    eval();
    need(bool(d_.parked) == !positive && bool(d_.protocol_fault) == malformed
         && bool(d_.abort_valid) == offer_stuck && !d_.abort_permit && !d_.abort_ready && !d_.result_valid
         && bool(d_.abort_ack_valid) == (early || bad_after) && !d_.abort_ack_ready
         && d_.discard_result_valid == (role_bad ? 2 : 0) && !d_.discard_result_ready
         && bool(waiting_) == !positive && bool(owned_) == malformed && bool(issued_) == bad_after,
         "finished receipts hid unresolved original ownership or advertised unauthorized reuse");
    need(n_.groups == (positive ? 12u : 1u) && n_.books == (positive ? 2u : 1u)
         && n_.local_bad == (positive ? 10u : 0u)
         && n_.paid[0] == (positive ? 2u : 1u) && n_.good[0] == n_.paid[0]
         && n_.paid[1] == (positive ? 2u : role_bad ? 0u : 1u)
         && n_.good[1] + unsigned(is_lower_no) == n_.paid[1]
         && n_.one_paid_hold == ((positive || role_bad || is_lower_no) ? Hold : 0)
         && n_.both_safe_gap == (positive ? Hold : 0)
         && n_.issued == (positive ? 2u : (bad_after || is_ep_no) ? 1u : 0u)
         && n_.settle_gap == n_.issued * Hold
         && n_.presented_hold == (positive || early ? 2 * Hold : late ? 3 * Hold
                                  : (bad_after || is_ep_no) ? Hold : 0)
         && n_.fenced_hold == (early ? Hold : late ? 2 * Hold : 0)
         && n_.ack_good == (positive ? 2u : 0u) && n_.ack_no == unsigned(is_ep_no)
         && n_.ack_bad == ((early || bad_after) ? Hold : 0)
         && n_.lower_no == unsigned(is_lower_no) && n_.lower_bad == (role_bad ? Hold : 0)
         && n_.result == (positive ? 12u : unsigned(known_no))
         && n_.result_hold == (positive ? 10 * Short + 2 * Hold : known_no ? Hold : 0)
         && n_.next_hold >= Hold,
         "distinct whole group, both original discard lanes, authorized issue/ACK, or receipt holds diverged");

    const char* label = positive ? "directed" : late ? "late_fence" : early ? "early_ack"
        : mode == Mode::Partial ? "partial_mask" : mode == Mode::WrongAck ? "wrong_ack"
        : role_bad ? "wrong_role" : is_lower_no ? "discard_refused" : "endpoint_refused";
    std::cout << "PASS dxa_stock_abort_retire_owner_" << label
              << " checks=" << n_.checks << " cycles=" << n_.cycles
              << " groups=" << n_.groups << " books=" << n_.books << " local_bad=" << n_.local_bad
              << " discard_paid0=" << n_.paid[0] << " discard_paid2=" << n_.paid[1]
              << " discard_good0=" << n_.good[0] << " discard_good2=" << n_.good[1]
              << " one_paid_hold=" << n_.one_paid_hold << " both_safe_gap=" << n_.both_safe_gap
              << " presented_hold=" << n_.presented_hold << " fenced_hold=" << n_.fenced_hold
              << " issued=" << n_.issued << " settle_gap=" << n_.settle_gap << " ack_good=" << n_.ack_good
              << " ack_no=" << n_.ack_no << " ack_bad_hold=" << n_.ack_bad
              << " discard_no=" << n_.lower_no << " discard_bad_hold=" << n_.lower_bad
              << " results=" << n_.result << " result_hold=" << n_.result_hold << " next_hold=" << n_.next_hold
              << " parked=" << parked_ << " protocol_fault=" << protocol_ << '\n';
    d_.final();
}

void book_first(Bench& b) {
    b.seal(first.t, Two);
    b.queue(first);
    b.admit();
}
void offer_first(Bench& b) {
    book_first(b);
    b.pay_receipts(Two);
    b.wait_offer();
    b.hold_offer();
}

void directed(Bench& b) {
    b.phase("malformed_future_groups_do_not_book_or_burn_floors");
    std::array<Group, 7> invalid{};
    invalid.fill(far);
    invalid[0].succeeded = true;
    invalid[1].projected = 1;
    invalid[2].kinds = 3u | (2u << 3);
    invalid[3].status = 0x0203;
    invalid[4].t.slots = 3u | (6u << 5);
    invalid[5].t.epoch = 0;
    invalid[6].t.seq = pair(0xe124a188u, 0xe124a188u);
    for (const auto& g : invalid)
        b.local(g);

    b.phase("role2_true_paid_while_role0_and_then_current_seal_independently_owed");
    book_first(b);
    b.pay_receipts(2);
    b.wait_collect(Hold);
    b.seal(first.t, 1);
    b.pay_receipts(1);
    b.wait_collect(Hold);
    b.seal(first.t, Two);
    b.wait_offer();

    Group stale_epoch = next;
    stale_epoch.t.epoch = first.t.epoch;
    b.phase("one_real_abort_offer_and_older_result_bind_while_new_group_is_held");
    b.queue(stale_epoch, true);
    b.hold_offer();
    b.issue();
    b.wait_terminal();
    b.present_ack(AKind::Good);
    b.pay_ack();
    b.seal(next.t, 0); // No live seal permission is needed to preserve an already earned result.
    b.take(Hold);

    b.phase("original_group_and_either_individual_member_floor_enforced");
    b.admit();
    b.take(Short);
    Group stale0 = next, stale2 = next;
    stale0.t.seq = put(next.t.seq, 0, 32, lane(first.t.seq, 0, 32));
    stale2.t.seq = put(next.t.seq, 1, 32, lane(first.t.seq, 1, 32));
    b.local(stale0);
    b.local(stale2);

    b.phase("both_distinct_fresh_private_result_rows_acknowledged_once");
    b.seal(next.t, Two);
    b.queue(next);
    b.admit();
    b.pay_receipts(Two);
    b.wait_offer();
    b.hold_offer();
    b.issue();
    b.wait_terminal();
    b.present_ack(AKind::Good);
    b.pay_ack();
    b.take(Hold);
    b.finish(Mode::Directed);
}

void negative(Bench& b, Mode mode) {
    if (mode == Mode::WrongRole || mode == Mode::DiscardNo) {
        b.phase("original_role0_accepted_while_role2_owed");
        book_first(b);
        b.pay_receipts(1);
        b.wait_collect(Hold);
        if (mode == Mode::WrongRole) {
            b.phase("logical_lane1_is_not_physical_role2");
            b.offer_receipts(2, 0, true);
            b.queue(next);
        } else {
            b.phase("exact_paid_role2_slot_refusal_never_offers_abort");
            b.pay_receipts(2, 2);
            b.queue(next);
            b.take(Hold);
        }
        b.hold_fault();
    } else {
        b.phase("both_real_typed_model_discard_payments_before_held_abort");
        offer_first(b);
        if (mode == Mode::LateFence) {
            b.phase("live_seal_drops_at_otherwise_receptive_abort_offer");
            b.desire(true);
            b.seal(first.t, 1);
            b.fenced();
            b.phase("restored_exact_seal_does_not_reauthorize_original_held_offer");
            b.seal(first.t, Two);
            b.queue(next);
            b.fenced();
        } else if (mode == Mode::EarlyAck) {
            b.phase("otherwise_exact_early_ack_on_would_have_been_issue_edge");
            b.present_ack(AKind::Good);
            b.desire(true);
            b.queue(next);
            b.fenced();
        } else {
            b.issue();
            b.wait_terminal();
            if (mode == Mode::EndpointNo) {
                b.phase("exact_zero_effect_lower_refusal_distinct_from_protocol_fault");
                b.present_ack(AKind::Refused);
                b.pay_ack();
                b.queue(next);
                b.take(Hold);
            } else {
                b.phase(mode == Mode::Partial ? "owned_ACK_partial_physical_role_mask"
                                              : "owned_ACK_wrong_full_role2_member_seq");
                b.present_ack(mode == Mode::Partial ? AKind::Partial : AKind::Foreign);
                b.queue(next);
            }
            b.hold_fault();
        }
    }
    b.finish(mode);
}
} // namespace

int main(int argc, char** argv) {
    try {
        Mode mode = Mode::Directed;
        const std::string_view arg = argc == 2 ? argv[1] : "";
        if (argc == 2 && arg == "--late-fence")
            mode = Mode::LateFence;
        else if (argc == 2 && arg == "--early-ack")
            mode = Mode::EarlyAck;
        else if (argc == 2 && arg == "--partial-mask")
            mode = Mode::Partial;
        else if (argc == 2 && arg == "--wrong-ack")
            mode = Mode::WrongAck;
        else if (argc == 2 && arg == "--wrong-role")
            mode = Mode::WrongRole;
        else if (argc == 2 && arg == "--discard-refused")
            mode = Mode::DiscardNo;
        else if (argc == 2 && arg == "--endpoint-refused")
            mode = Mode::EndpointNo;
        else if (argc != 1)
            throw std::runtime_error("usage: tb_dxa_stock_abort_retire_owner [--late-fence|--early-ack|--partial-mask|--wrong-ack|--wrong-role|--discard-refused|--endpoint-refused]");
        VerilatedContext ctx;
        ctx.commandArgs(argc, argv);
        ctx.assertOn(true);
        Bench b(ctx);
        if (mode == Mode::Directed)
            directed(b);
        else
            negative(b, mode);
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "FAIL dxa_stock_abort_retire_owner " << e.what() << '\n';
        return 1;
    }
}

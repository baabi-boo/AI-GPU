// SPDX-License-Identifier: Apache-2.0
//
// Isolated role-0 owner verification. Trusted failed-member/seal records and
// the typed downstream acknowledgement are BFMs. This does not model stock
// barrier RAM, wake, group retirement, or source release.

#include "VVX_dxa_barrier_failure_discard_owner.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>

namespace {
using Top = VVX_dxa_barrier_failure_discard_owner;
constexpr unsigned Role = 0, Slot = 5, Hold = 8, ShortHold = 3;
enum Status : unsigned { Discarded = 0, BadFailure = 1, BadSeal = 2, SlotRefused = 3 };
enum class Stage { Idle, Offer, Wait, Result };
enum class Ack { Applied, SlotNotDiscardable, WrongPhase, Wake };
enum class Mode { Directed, Refused, Early, WrongPhase, Wake };

struct Ticket {
    uint32_t group, seq;
    unsigned role, slot;
    bool phase;

    bool operator==(const Ticket& b) const {
        return group == b.group && seq == b.seq && role == b.role && slot == b.slot && phase == b.phase;
    }
};

struct Failure {
    Ticket key;
    uint32_t bytes, seal_group, seal_seq;
    unsigned seal_role;
    unsigned kind = 3, status = 3;
    bool group_succeeded = false, projected = true, sealed = true;
};

Failure member(uint32_t group, uint32_t seq, bool phase, uint32_t bytes) {
    return {{group, seq, Role, Slot, phase}, bytes, group, seq, Role};
}

const Failure old = member(0x9100002a, 0x81100036, true, 0x11335220);
const Failure fresh = member(0x9200002a, 0x82100036, false, 0xa1397640);
const Failure future = member(0xf2100045, 0xef100057, false, 0x6154a881);

struct Intake {
    Failure value;
    std::optional<Status> denial;
};

struct Count {
    unsigned checks = 0, cycles = 0, failure = 0, book = 0, local_failure = 0, local_seal = 0;
    unsigned issue = 0, apply = 0, slot_refused = 0, result = 0;
    unsigned offer_hold = 0, ended_hold = 0, lower_gap = 0, intake_hold = 0, ack_refused = 0;
};

class Bench {
public:
    explicit Bench(VerilatedContext& ctx);
    void phase(const char* label) { phase_ = label; }
    void enqueue(Failure f, std::optional<Status> expected = {});
    void intake();
    void local(Failure f, Status why);
    void hold_discard(unsigned cycles = Hold);
    void issue();
    void wait_ack();
    void present_ack(Ack kind);
    void pay_ack();
    void refuse_ack_once();
    void take(unsigned cycles);
    void hold_blocked(unsigned cycles = Hold);
    void finish(Mode mode);

private:
    void need(bool good, const char* why) {
        ++n_.checks;
        if (!good)
            throw std::runtime_error(std::string(phase_) + " c" + std::to_string(n_.cycles) + ": " + why);
    }
    void eval() { d_.clk = 0; d_.eval(); }
    void step();
    void monitor();
    Ticket offered() const;
    Ticket result() const;
    Ticket ack_bits() const;
    void drive(Failure f);

    Top d_;
    Stage stage_ = Stage::Idle;
    std::optional<Intake> waiting_;
    std::optional<Failure> owned_;
    std::optional<Ticket> issued_;
    std::optional<Ticket> lower_ack_;
    std::optional<Ack> ack_kind_;
    std::optional<Status> result_kind_;
    bool parked_ = false, fault_ = false;
    const char* phase_ = "reset";
    Count n_;
};

Bench::Bench(VerilatedContext& ctx) : d_(&ctx) {
    d_.reset = 1;
    d_.failure_valid = 0;
    d_.discard_ready = 0;
    d_.result_ready = 0;
    d_.discard_ack_valid = 0;
    d_.discard_ack_group_epoch = 0;
    d_.discard_ack_role = 0;
    d_.discard_ack_member_seq = 0;
    d_.discard_ack_bar_slot = 0;
    d_.discard_ack_bar_phase = 0;
    d_.discard_ack_status = 0;
    d_.discard_ack_state_write = 0;
    d_.discard_ack_phase_unchanged = 0;
    d_.discard_ack_wake = 0;
    drive(old);
    for (unsigned i = 0; i < 3; ++i)
        step();
    d_.reset = 0;
    step();
    need(d_.configuration_ok && d_.failure_ready && !d_.busy,
         "actual role-0 owner failed coordinated reset");
}

Ticket Bench::offered() const {
    return {d_.discard_group_epoch, d_.discard_member_seq, d_.discard_role,
            d_.discard_bar_slot, bool(d_.discard_bar_phase)};
}
Ticket Bench::result() const {
    return {d_.result_group_epoch, d_.result_member_seq, d_.result_role,
            d_.result_bar_slot, bool(d_.result_bar_phase)};
}
Ticket Bench::ack_bits() const {
    return {d_.discard_ack_group_epoch, d_.discard_ack_member_seq, d_.discard_ack_role,
            d_.discard_ack_bar_slot, bool(d_.discard_ack_bar_phase)};
}

void Bench::drive(Failure f) {
    d_.failure_group_epoch = f.key.group;
    d_.failure_member_seq = f.key.seq;
    d_.failure_role = f.key.role;
    d_.failure_bar_slot = f.key.slot;
    d_.failure_bar_phase = f.key.phase;
    d_.failure_member_bytes = f.bytes;
    d_.failure_group_succeeded = f.group_succeeded;
    d_.failure_member_projected = f.projected;
    d_.failure_member_kind = f.kind;
    d_.failure_member_status = f.status;
    d_.failure_seal_valid = f.sealed;
    d_.failure_seal_group_epoch = f.seal_group;
    d_.failure_seal_role = f.seal_role;
    d_.failure_seal_member_seq = f.seal_seq;
}

void Bench::step() {
    eval();
    if (d_.reset) {
        need(!d_.failure_ready && !d_.discard_valid && !d_.discard_ack_ready && !d_.result_valid
             && !d_.busy && !d_.parked && !d_.protocol_fault,
             "reset did not close all accepted ownership paths");
    } else {
        monitor();
    }
    d_.clk = 1;
    d_.eval();
    eval();
    ++n_.cycles;
}

void Bench::monitor() {
    const bool accept_failure = stage_ == Stage::Idle && !parked_ && !ack_kind_;
    const bool offer = stage_ == Stage::Offer, terminal = stage_ == Stage::Result;
    const bool exact_ack = ack_kind_ == Ack::Applied || ack_kind_ == Ack::SlotNotDiscardable;
    const bool accept_ack = stage_ == Stage::Wait && !parked_ && exact_ack;
    need(d_.configuration_ok && bool(d_.busy) == (stage_ != Stage::Idle)
         && bool(d_.parked) == parked_ && bool(d_.protocol_fault) == fault_,
         "actual owner state disagreed with genuine accepted debt/diagnostic class");
    need(bool(d_.failure_ready) == accept_failure && bool(d_.failure_valid) == bool(waiting_),
         "fresh failure admission bypassed a held result, older debt or park");
    need(bool(d_.discard_valid) == offer,
         "lower discard VALID was fabricated, dropped while held, or kept after actual issue");
    need(bool(d_.discard_ack_ready) == accept_ack && bool(d_.discard_ack_valid) == bool(ack_kind_),
         "typed ACK either missed real earlier issue or spent an early/wrong/waking head");
    need(bool(d_.result_valid) == terminal && bool(owned_) == (stage_ != Stage::Idle),
         "native result preceded valid ownership and actual local rejection or matching payment");
    if (waiting_) {
        const auto& f = waiting_->value;
        need(d_.failure_group_epoch == f.key.group && d_.failure_member_seq == f.key.seq
             && d_.failure_role == f.key.role && d_.failure_bar_slot == f.key.slot
             && bool(d_.failure_bar_phase) == f.key.phase && d_.failure_member_bytes == f.bytes
             && bool(d_.failure_group_succeeded) == f.group_succeeded
             && bool(d_.failure_member_projected) == f.projected && d_.failure_member_kind == f.kind
             && d_.failure_member_status == f.status && bool(d_.failure_seal_valid) == f.sealed
             && d_.failure_seal_group_epoch == f.seal_group && d_.failure_seal_role == f.seal_role
             && d_.failure_seal_member_seq == f.seal_seq,
             "upstream BFM failed to hold its original failure/seal record");
        if (!accept_failure)
            ++n_.intake_hold;
    }
    if (offer) {
        need(owned_ && !issued_ && offered() == owned_->key,
             "stalled lower discard lost full group/role/member/slot/original phase");
        if (!d_.discard_ready)
            ++n_.offer_hold;
    }
    if (terminal) {
        need(owned_ && result_kind_ && result() == owned_->key && d_.result_status == *result_kind_
             && d_.result_member_bytes == owned_->bytes,
             "outward result lost original identity/bytes, correct kind or held fields");
        if (!d_.result_ready)
            ++n_.ended_hold;
    }
    if (stage_ == Stage::Wait && !ack_kind_)
        ++n_.lower_gap;

    if (ack_kind_) {
        need(lower_ack_ && ack_bits() == *lower_ack_
             && d_.discard_ack_status == (*ack_kind_ == Ack::SlotNotDiscardable ? 1 : 0)
             && bool(d_.discard_ack_state_write) == (*ack_kind_ != Ack::SlotNotDiscardable)
             && bool(d_.discard_ack_phase_unchanged) == (*ack_kind_ != Ack::SlotNotDiscardable)
             && bool(d_.discard_ack_wake) == (*ack_kind_ == Ack::Wake),
             "downstream BFM failed to hold its typed witness");
        if (!accept_ack) {
            parked_ = fault_ = true;
            ++n_.ack_refused;
        }
    }

    if (accept_failure && waiting_) {
        owned_ = waiting_->value;
        result_kind_ = waiting_->denial;
        waiting_.reset();
        ++n_.failure;
        if (result_kind_) {
            need(*result_kind_ == BadFailure || *result_kind_ == BadSeal,
                 "fixture prescribed a lower result as local admission outcome");
            n_.local_failure += unsigned(*result_kind_ == BadFailure);
            n_.local_seal += unsigned(*result_kind_ == BadSeal);
            stage_ = Stage::Result;
        } else {
            ++n_.book;
            stage_ = Stage::Offer;
        }
    } else if (offer && d_.discard_ready) {
        issued_ = offered();
        stage_ = Stage::Wait;
        ++n_.issue;
    } else if (accept_ack) {
        need(issued_ && lower_ack_ && *lower_ack_ == *issued_,
             "accepted typed ACK did not belong to earlier actual original issue");
        const bool applied = *ack_kind_ == Ack::Applied;
        result_kind_ = applied ? Discarded : SlotRefused;
        if (!applied)
            parked_ = true;
        n_.apply += unsigned(applied);
        n_.slot_refused += unsigned(!applied);
        stage_ = Stage::Result;
    } else if (terminal && d_.result_ready) {
        ++n_.result;
        owned_.reset();
        issued_.reset();
        result_kind_.reset();
        stage_ = Stage::Idle;
    }
}

void Bench::enqueue(Failure f, std::optional<Status> expected) {
    need(!waiting_ && !d_.failure_valid, "fixture overwrote a still-offered failure record");
    waiting_ = Intake{f, expected};
    drive(f);
    d_.failure_valid = 1;
    eval();
}

void Bench::intake() {
    need(stage_ == Stage::Idle && waiting_ && !parked_ && !ack_kind_,
         "fixture attempted to take a new request with older unresolved debt");
    step();
    need(!waiting_ && owned_, "new failure lacked its genuine accepted edge");
    d_.failure_valid = 0;
    eval();
}

void Bench::local(Failure f, Status why) {
    enqueue(f, why);
    intake();
    take(ShortHold);
}

void Bench::hold_discard(unsigned cycles) {
    need(stage_ == Stage::Offer && !d_.discard_ready, "fixture did not hold a real older discard offer");
    for (unsigned i = 0; i < cycles; ++i)
        step();
}

void Bench::issue() {
    need(stage_ == Stage::Offer && d_.discard_valid && !issued_ && !d_.discard_ready,
         "fixture advanced a nonexistent or already owned lower discard");
    d_.discard_ready = 1;
    step();
    d_.discard_ready = 0;
    eval();
    need(stage_ == Stage::Wait && issued_ && !d_.discard_valid,
         "lower did not accept the exact held ticket once");
}

void Bench::wait_ack() {
    need(stage_ == Stage::Wait && issued_ && !ack_kind_, "fixture delayed an unrelated lower record");
    for (unsigned i = 0; i < Hold; ++i)
        step();
}

void Bench::present_ack(Ack kind) {
    need(!ack_kind_ && !d_.discard_ack_valid, "fixture replaced an already held ACK");
    if (stage_ == Stage::Offer) {
        need(kind == Ack::Applied && d_.discard_valid && !d_.discard_ready && !issued_,
             "early probe was not an otherwise exact lower witness against an offered, unissued ticket");
        lower_ack_ = offered();
    } else {
        need(stage_ == Stage::Wait && issued_, "fixture supplied a terminal without an original actual issue");
        lower_ack_ = *issued_;
    }
    if (kind == Ack::WrongPhase)
        lower_ack_->phase = !lower_ack_->phase;
    const auto& ack = *lower_ack_;
    ack_kind_ = kind;
    d_.discard_ack_group_epoch = ack.group;
    d_.discard_ack_role = ack.role;
    d_.discard_ack_member_seq = ack.seq;
    d_.discard_ack_bar_slot = ack.slot;
    d_.discard_ack_bar_phase = ack.phase;
    d_.discard_ack_status = kind == Ack::SlotNotDiscardable ? 1 : 0;
    d_.discard_ack_state_write = kind != Ack::SlotNotDiscardable;
    d_.discard_ack_phase_unchanged = kind != Ack::SlotNotDiscardable;
    d_.discard_ack_wake = kind == Ack::Wake;
    d_.discard_ack_valid = 1;
    eval();
}

void Bench::pay_ack() {
    need(stage_ == Stage::Wait && issued_ && d_.discard_ack_valid && d_.discard_ack_ready
         && !d_.discard_valid && !d_.result_valid,
         "genuine separate ACK did not require the earlier issued owner");
    step();
    ack_kind_.reset();
    lower_ack_.reset();
    d_.discard_ack_valid = 0;
    eval();
    need(stage_ == Stage::Result && d_.result_valid, "actual matching typed payment did not publish afterward");
}

void Bench::refuse_ack_once() {
    need(stage_ == Stage::Wait && issued_ && d_.discard_ack_valid && !d_.discard_ack_ready && !parked_,
         "malformed ACK was not presented against a genuinely paid lower offer");
    step();
    need(parked_ && fault_ && d_.parked && d_.protocol_fault && !d_.result_valid,
         "malformed ACK did not isolate the original owed transaction");
}

void Bench::take(unsigned cycles) {
    need(stage_ == Stage::Result && !d_.result_ready && d_.result_valid,
         "held private result was not present after its distinct owning edge");
    for (unsigned i = 0; i < cycles; ++i)
        step();
    d_.result_ready = 1;
    step();
    d_.result_ready = 0;
    eval();
    need(stage_ == Stage::Idle && !d_.result_valid && !owned_, "private result did not retire once on actual acceptance");
}

void Bench::hold_blocked(unsigned cycles) {
    need(waiting_ && parked_ && d_.failure_valid && !d_.failure_ready,
         "new genuine valid failure was not offered against the realistic closed scope");
    for (unsigned i = 0; i < cycles; ++i)
        step();
}

void Bench::finish(Mode mode) {
    const bool directed = mode == Mode::Directed, denied = mode == Mode::Refused, early = mode == Mode::Early;
    const bool malformed = !directed && !denied;
    eval();
    need(bool(d_.parked) == !directed && bool(d_.protocol_fault) == malformed
         && !d_.discard_valid && !d_.discard_ack_ready && !d_.result_valid
         && bool(waiting_) == !directed && bool(owned_) == malformed && bool(issued_) == malformed
         && bool(ack_kind_) == malformed && bool(d_.discard_ack_valid) == malformed
         && bool(d_.busy) == malformed,
         "final owner was silently cleared, or a settled transaction remained spuriously live");
    need(n_.failure == (directed ? 16u : 1u) && n_.book == (directed ? 2u : 1u)
         && n_.local_failure == (directed ? 10u : 0u) && n_.local_seal == (directed ? 4u : 0u)
         && n_.issue == n_.book && n_.apply == (directed ? 2u : 0u)
         && n_.slot_refused == unsigned(denied) && n_.result == (directed ? 16u : unsigned(denied))
         && n_.offer_hold == (directed ? 2 * Hold : Hold + (early ? ShortHold : 0))
         && n_.lower_gap == (directed ? 2 * Hold : (early ? 0u : Hold))
         && n_.ended_hold == (directed ? 14 * ShortHold + 2 * Hold : (denied ? Hold : 0u))
         && n_.intake_hold == (directed ? 3 * Hold + 3 : denied ? 2 * Hold + 1 : Hold)
         && n_.ack_refused == (malformed ? Hold + 1 + (early ? ShortHold : 0) : 0),
         "distinct local rejections/real lower issues/typed payments or hold counts diverged");

    const char* label = directed ? "directed" : denied ? "slot_refused" : early ? "early_ack"
        : mode == Mode::WrongPhase ? "wrong_phase" : "wake_ack";
    std::cout << "PASS dxa_barrier_failure_discard_owner_" << label
              << " checks=" << n_.checks << " cycles=" << n_.cycles
              << " failure=" << n_.failure << " book=" << n_.book << " local_failure=" << n_.local_failure
              << " local_seal=" << n_.local_seal << " issue=" << n_.issue << " ack_applied=" << n_.apply
              << " ack_slot_refused=" << n_.slot_refused << " result=" << n_.result
              << " offer_hold=" << n_.offer_hold << " result_hold=" << n_.ended_hold
              << " lower_gap=" << n_.lower_gap << " intake_hold=" << n_.intake_hold
              << " ack_refused=" << n_.ack_refused << " parked=" << parked_ << " protocol_fault=" << fault_ << '\n';
    d_.final();
}

void directed(Bench& b) {
    b.phase("invalid_failure_context_never_issues_or_changes_floors");
    std::array<Failure, 8> invalid;
    invalid.fill(future);
    invalid[0].group_succeeded = true;
    invalid[1].projected = false;
    invalid[2].kind = 2;
    invalid[3].status = 2;
    invalid[4].key.role = invalid[4].seal_role = 2;
    invalid[5].key.slot = Slot + 1;
    invalid[6].key.group = invalid[6].seal_group = 0;
    invalid[7].key.seq = invalid[7].seal_seq = 0;
    for (const auto& bad : invalid)
        b.local(bad, BadFailure);

    b.phase("absent_or_not_exact_bound_seal_never_books");
    std::array<Failure, 4> unsealed;
    unsealed.fill(future);
    unsealed[0].sealed = false;
    unsealed[1].seal_group ^= 0x01000000u;
    unsealed[2].seal_role = 2;
    unsealed[3].seal_seq ^= 0x10000000u;
    for (const auto& bad : unsealed)
        b.local(bad, BadSeal);

    b.phase("exact_old_failure_retained_with_distinct_later_offer");
    b.enqueue(old);
    b.intake();
    auto same_group = member(old.key.group, fresh.key.seq, false, 0x31415926);
    b.enqueue(same_group, BadFailure);
    b.hold_discard();
    b.issue();
    b.wait_ack();
    b.present_ack(Ack::Applied);
    b.pay_ack();
    b.take(Hold);

    b.phase("no_same_group_or_same_member_reuse_after_original_result_paid");
    b.intake(); // The already held immutable request can only pay after old result acceptance.
    b.take(ShortHold);
    b.local(member(fresh.key.group, old.key.seq, false, 0xa0944570), BadFailure);

    b.phase("both_full_epoch_fields_advance_and_other_original_phase_retires");
    b.enqueue(fresh);
    b.intake();
    b.hold_discard();
    b.issue();
    b.wait_ack();
    b.present_ack(Ack::Applied);
    b.pay_ack();
    b.take(Hold);
    b.finish(Mode::Directed);
}

void negative(Bench& b, Mode mode) {
    b.phase("exact_old_failure_and_still_owned_lower_offer");
    b.enqueue(old);
    b.intake();
    b.hold_discard();
    if (mode == Mode::Early) {
        b.phase("identical_early_ack_retained_unmodified_through_later_real_issue");
        b.present_ack(Ack::Applied);
        b.hold_discard(ShortHold);
    }
    b.issue();
    if (mode != Mode::Early)
        b.wait_ack();
    if (mode == Mode::Refused) {
        b.phase("matching_no_write_no_wake_slot_refusal_not_protocol_fault");
        b.present_ack(Ack::SlotNotDiscardable);
        b.pay_ack();
        b.enqueue(fresh);
        b.take(Hold);
    } else {
        if (mode == Mode::WrongPhase) {
            b.phase("matched_other_fields_wrong_immutable_phase");
            b.present_ack(Ack::WrongPhase);
        } else if (mode == Mode::Wake) {
            b.phase("matching_identity_cannot_certify_a_waking_discard");
            b.present_ack(Ack::Wake);
        }
        if (mode != Mode::Early)
            b.refuse_ack_once();
        b.enqueue(fresh);
    }
    b.phase("old_lower_obligation_blocks_a_genuine_new_valid_record");
    b.hold_blocked();
    b.finish(mode);
}
} // namespace

int main(int argc, char** argv) {
    const std::string_view arg = argc == 2 ? argv[1] : "";
    try {
        Mode mode = Mode::Directed;
        if (argc == 2 && arg == "--slot-refused")
            mode = Mode::Refused;
        else if (argc == 2 && arg == "--early-ack")
            mode = Mode::Early;
        else if (argc == 2 && arg == "--wrong-phase")
            mode = Mode::WrongPhase;
        else if (argc == 2 && arg == "--wake-ack")
            mode = Mode::Wake;
        else if (argc != 1)
            throw std::runtime_error("usage: tb_dxa_barrier_failure_discard_owner [--slot-refused|--early-ack|--wrong-phase|--wake-ack]");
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
        std::cerr << "FAIL dxa_barrier_failure_discard_owner " << e.what() << '\n';
        return 1;
    }
}

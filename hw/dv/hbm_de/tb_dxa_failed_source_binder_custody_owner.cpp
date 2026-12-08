// SPDX-License-Identifier: Apache-2.0
//
// Isolated pin-level tests for the P126 coordinator. The lower binder is
// modeled: its raw class changes only after the DUT's real apply output.
// These tests neither mount the stock binder nor run the memory datapath.
#include "VVX_dxa_failed_source_binder_custody_owner.h"

#include <cstdint>
#include <initializer_list>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>

namespace {
using Model = VVX_dxa_failed_source_binder_custody_owner;
using Word = std::uint32_t;
using DoubleWord = std::uint64_t;

constexpr DoubleWord packed(Word role0, Word role2) {
    return DoubleWord{role0} | (DoubleWord{role2} << 32U);
}

struct Source {
    bool slot;
    Word source_epoch;
    Word group_epoch;
    Word base;
    Word end;
    DoubleWord member_seq;

    bool operator==(const Source& rhs) const {
        return slot == rhs.slot && source_epoch == rhs.source_epoch && group_epoch == rhs.group_epoch
            && base == rhs.base && end == rhs.end && member_seq == rhs.member_seq;
    }
};

struct Command {
    Word tag;
    Word prior_tag;
    Word maintenance_tag;
    Source source;

    bool operator==(const Command& rhs) const {
        return tag == rhs.tag && prior_tag == rhs.prior_tag && maintenance_tag == rhs.maintenance_tag
            && source == rhs.source;
    }
};

struct Result {
    Command command;
    unsigned status;
    bool before_parked;
    bool after_failed_custody;

    bool operator==(const Result& rhs) const {
        return command == rhs.command && status == rhs.status && before_parked == rhs.before_parked
            && after_failed_custody == rhs.after_failed_custody;
    }
};

constexpr std::uint8_t kApplied = 0;
constexpr std::uint8_t kBadCommand = 1;
constexpr std::uint8_t kUnsafe = 2;
constexpr Source kSource{true, 0xbf011123U, 0x55446eb1U, 0x7fffff80U, 0x80000000U,
                         packed(0x276a320fU, 0xef582d31U)};
constexpr Command kCommand{0x6ead401fU, 0xcba71961U, 0x88026da3U, kSource};

struct Stats {
    unsigned checks = 0;
    unsigned cycles = 0;
    unsigned cases = 0;
    unsigned prior_pays = 0;
    unsigned cmd_pays = 0;
    unsigned apply_pulses = 0;
    unsigned modeled_changes = 0;
    unsigned ack_pays = 0;
    unsigned result_pays = 0;
    unsigned applied_results = 0;
    unsigned bad_command_results = 0;
    unsigned unsafe_results = 0;
    unsigned result_held = 0;
    unsigned command_blocked = 0;
    unsigned ack_blocked = 0;
    unsigned stopped_samples = 0;
    unsigned fault_samples = 0;

    void add(const Stats& other) {
        checks += other.checks;
        cycles += other.cycles;
        cases += other.cases;
        prior_pays += other.prior_pays;
        cmd_pays += other.cmd_pays;
        apply_pulses += other.apply_pulses;
        modeled_changes += other.modeled_changes;
        ack_pays += other.ack_pays;
        result_pays += other.result_pays;
        applied_results += other.applied_results;
        bad_command_results += other.bad_command_results;
        unsafe_results += other.unsafe_results;
        result_held += other.result_held;
        command_blocked += other.command_blocked;
        ack_blocked += other.ack_blocked;
        stopped_samples += other.stopped_samples;
        fault_samples += other.fault_samples;
    }

    void report(std::string_view mode) const {
        std::cout << "PASS dxa_failed_source_binder_custody_owner_" << mode
                  << " checks=" << checks << " cycles=" << cycles << " cases=" << cases
                  << " prior_pays=" << prior_pays << " cmd_pays=" << cmd_pays
                  << " apply_pulses=" << apply_pulses << " modeled_changes=" << modeled_changes
                  << " ack_pays=" << ack_pays << " result_pays=" << result_pays
                  << " applied_results=" << applied_results << " bad_command_results=" << bad_command_results
                  << " unsafe_results=" << unsafe_results << " result_held=" << result_held
                  << " command_blocked=" << command_blocked << " ack_blocked=" << ack_blocked
                  << " stopped_samples=" << stopped_samples << " fault_samples=" << fault_samples << '\n';
    }
};

class Bench {
    VerilatedContext context_;
    std::string_view phase_;
    unsigned prior_good_edge_ = 0;
    unsigned cmd_edge_ = 0;
    unsigned apply_edge_ = 0;
    unsigned change_edge_ = 0;
    unsigned ack_edge_ = 0;
    std::optional<Command> accepted_;
    std::optional<Result> held_;

    static VerilatedContext* single_threaded(VerilatedContext& context) {
        context.threads(1);
        return &context;
    }

public:
    Model d{single_threaded(context_)};
    Stats stats;

    explicit Bench(std::string_view phase) : phase_(phase) {
        stats.cases = 1;
        d.clk = 0;
        d.reset = 1;
        d.prior_paid = 0;
        d.prior_status = kApplied;
        d.prior_slot = kSource.slot;
        d.prior_tag = kCommand.prior_tag;
        d.prior_maintenance_tag = kCommand.maintenance_tag;
        d.prior_source_epoch = kSource.source_epoch;
        d.prior_group_epoch = kSource.group_epoch;
        d.prior_source_base = kSource.base;
        d.prior_source_end = kSource.end;
        d.prior_before_prepared = 3;
        d.prior_after_prepared = 1;
        d.prior_failed_held = 2;

        d.scope_live = 1;
        d.scope_slot = kSource.slot;
        d.scope_source_epoch = kSource.source_epoch;
        d.scope_group_epoch = kSource.group_epoch;
        d.scope_source_base = kSource.base;
        d.scope_source_end = kSource.end;
        d.scope_member_seq = kSource.member_seq;
        d.scope_current_safe = 1;
        d.hard_fault = 0;

        d.lender_live = 3;
        d.lender_epoch = packed(0x01919a4bU, kSource.source_epoch);
        d.lender_prepared = 1;
        d.lender_loaned = 0;
        d.lender_failed_held = 2;
        d.lender_write_paid = 15;
        d.lender_b_paid = 3;
        d.binder_active = 1;
        d.binder_epoch = kSource.group_epoch;
        d.binder_owned_failed = 1;
        d.binder_parked = 1;
        d.binder_failed_custody = 0;

        drive_command(kCommand, false);
        d.lower_ready = 0;
        drive_ack(kSource, true, true, kApplied, false);
        d.result_ready = 0;

        tick();
        tick();
        d.reset = 0;
        quiet();
        expect(!d.busy && !d.fault && !d.stopped, "reset did not establish inert selective owner");
    }

    ~Bench() { d.final(); }

    void expect(bool pass, std::string_view message) {
        ++stats.checks;
        if (!pass) {
            throw std::runtime_error(std::string(phase_) + " c" + std::to_string(stats.cycles)
                                     + ": " + std::string(message));
        }
    }

    void settle() { d.eval(); }

    void quiet() {
        settle();
        expect(!d.cmd_ready && !d.lower_apply && !d.ack_ready && !d.result_valid,
               "unexpected command grant, lower apply, lower payment, or public result");
    }

    void drive_command(const Command& command, bool valid = true) {
        d.cmd_valid = valid;
        d.cmd_tag = command.tag;
        d.cmd_prior_tag = command.prior_tag;
        d.cmd_maintenance_tag = command.maintenance_tag;
        d.cmd_slot = command.source.slot;
        d.cmd_source_epoch = command.source.source_epoch;
        d.cmd_group_epoch = command.source.group_epoch;
        d.cmd_source_base = command.source.base;
        d.cmd_source_end = command.source.end;
        d.cmd_member_seq = command.source.member_seq;
    }

    void drive_ack(const Source& source, bool before = true, bool after = true,
                   std::uint8_t status = kApplied, bool valid = true) {
        d.ack_valid = valid;
        d.ack_slot = source.slot;
        d.ack_source_epoch = source.source_epoch;
        d.ack_group_epoch = source.group_epoch;
        d.ack_source_base = source.base;
        d.ack_source_end = source.end;
        d.ack_member_seq = source.member_seq;
        d.ack_before_parked = before;
        d.ack_after_failed_custody = after;
        d.ack_status = status;
    }

    bool old_binder() const { return d.binder_parked != 0 && d.binder_failed_custody == 0; }
    bool new_binder() const { return d.binder_parked == 0 && d.binder_failed_custody != 0; }

    Source lower_tuple() const {
        return {d.lower_slot != 0, d.lower_source_epoch, d.lower_group_epoch, d.lower_source_base,
                d.lower_source_end, d.lower_member_seq};
    }

    Result result() const {
        return {{d.result_tag, d.result_prior_tag, d.result_maintenance_tag,
                 {d.result_slot != 0, d.result_source_epoch, d.result_group_epoch,
                  d.result_source_base, d.result_source_end, d.result_member_seq}},
                d.result_status, d.result_before_parked != 0, d.result_after_failed_custody != 0};
    }

    void tick() {
        settle();
        ++stats.cycles;
        expect(stats.cycles < 96U && !context_.gotFinish(), "runtime exceeded the bounded scenario");
        if (!d.reset) {
            sample();
        }
        context_.timeInc(1);
        d.clk = 1;
        d.eval();
        context_.timeInc(1);
        d.clk = 0;
        d.eval();
    }

    // Independently inspect true preedge handshake pins. In the model, a typed
    // lower ACK may become credible only after an earlier sampled raw change.
    void sample() {
        if (d.prior_paid) {
            ++stats.prior_pays;
            if (d.prior_status == kApplied) {
                prior_good_edge_ = stats.cycles;
            }
        }
        if (d.cmd_valid && !d.cmd_ready) {
            ++stats.command_blocked;
        }
        if (d.cmd_valid && d.cmd_ready) {
            expect(!accepted_ && prior_good_edge_ != 0 && prior_good_edge_ < stats.cycles,
                   "host accepted without unique older paid APPLIED evidence");
            accepted_ = Command{d.cmd_tag, d.cmd_prior_tag, d.cmd_maintenance_tag,
                                {d.cmd_slot != 0, d.cmd_source_epoch, d.cmd_group_epoch, d.cmd_source_base,
                                 d.cmd_source_end, d.cmd_member_seq}};
            cmd_edge_ = stats.cycles;
            ++stats.cmd_pays;
        }
        if (d.lower_apply) {
            expect(accepted_ && *accepted_ == kCommand && cmd_edge_ < stats.cycles && apply_edge_ == 0,
                   "wrong, same-edge, stale, or second lower apply");
            expect(lower_tuple() == kSource && old_binder() && d.lower_ready && d.scope_current_safe
                   && !d.hard_fault && !d.ack_valid, "lower apply ignored the exact tuple or independent current fence");
            apply_edge_ = stats.cycles;
            ++stats.apply_pulses;
        }
        if (new_binder() && change_edge_ == 0) {
            expect(apply_edge_ != 0 && apply_edge_ < stats.cycles,
                   "fixture made a lower state change before a real earlier apply");
            change_edge_ = stats.cycles;
            ++stats.modeled_changes;
        }
        if (d.ack_valid && !d.ack_ready) {
            ++stats.ack_blocked;
        }
        if (d.ack_valid && d.ack_ready) {
            expect(ack_edge_ == 0 && change_edge_ != 0 && change_edge_ < stats.cycles && new_binder()
                   && d.scope_current_safe && !d.hard_fault,
                   "accepted an early, repeated, or currently unsafe lower record");
            expect(Source{d.ack_slot != 0, d.ack_source_epoch, d.ack_group_epoch, d.ack_source_base,
                          d.ack_source_end, d.ack_member_seq} == kSource
                   && d.ack_before_parked && d.ack_after_failed_custody && d.ack_status == kApplied,
                   "accepted wrong lower tuple, class-transition flags, or status");
            ack_edge_ = stats.cycles;
            ++stats.ack_pays;
        }
        if (held_) {
            expect(d.result_valid && result() == *held_, "backpressured public result retracted or changed");
        }
        if (d.result_valid) {
            const Result offer = result();
            expect(accepted_ && offer.command == *accepted_ && cmd_edge_ < stats.cycles && offer.before_parked,
                   "public receipt is not the actual accepted administrator in the old PARKED scope");
            if (offer.status == kApplied) {
                expect(ack_edge_ != 0 && ack_edge_ < stats.cycles && offer.after_failed_custody && new_binder(),
                       "public success had no checked, previously paid lower transition");
            } else {
                expect(!offer.after_failed_custody && (offer.status == kBadCommand || offer.status == kUnsafe),
                       "denial reported an invented transition or undefined status");
            }
            if (!d.result_ready) {
                held_ = offer;
                ++stats.result_held;
            } else {
                expect(stats.result_pays == 0, "more than one outward terminal paid");
                held_.reset();
                ++stats.result_pays;
                stats.applied_results += static_cast<unsigned>(offer.status == kApplied);
                stats.bad_command_results += static_cast<unsigned>(offer.status == kBadCommand);
                stats.unsafe_results += static_cast<unsigned>(offer.status == kUnsafe);
            }
        }
        stats.stopped_samples += static_cast<unsigned>(d.stopped != 0);
        stats.fault_samples += static_cast<unsigned>(d.fault != 0);
    }

    void book_prior() {
        d.prior_paid = 1;
        quiet(); // Old paid prior cannot already open the new command on its own edge.
        tick();
        d.prior_paid = 0;
        settle();
        expect(d.cmd_ready && d.busy && !d.fault && !d.stopped && stats.cmd_pays == 0,
               "exact prior payment did not create a separate fresh administration slot");
    }

    void pay_command(const Command& command = kCommand) {
        drive_command(command);
        settle();
        expect(d.cmd_ready && !d.lower_apply && !d.ack_ready && !d.result_valid,
               "administrative input did not accept alone from the booked prior");
        tick();
        d.cmd_valid = 0;
        settle();
        expect(stats.cmd_pays == 1 && !d.cmd_ready, "administrative debt was not uniquely captured");
    }

    void start_apply() {
        d.lower_ready = 1;
        settle();
        expect(d.lower_apply && old_binder() && !d.ack_ready && !d.result_valid,
               "current exact prior and accepted administrator did not emit the real lower pulse alone");
        tick();
        d.lower_ready = 0;
        quiet();
        expect(old_binder() && stats.apply_pulses == 1 && stats.modeled_changes == 0,
               "lower offer was not a distinct edge before the modeled state transitions");
    }

    void model_change() {
        expect(stats.apply_pulses == 1 && stats.modeled_changes == 0 && old_binder(),
               "modeled class change without the observed actual lower pulse");
        d.binder_parked = 0;
        d.binder_failed_custody = 1;
        tick();
        expect(new_binder() && stats.modeled_changes == 1 && stats.ack_pays == 0,
               "modeled raw transition did not precede ACK payment");
    }

    void retire(unsigned status) {
        settle();
        expect(d.result_valid && result().status == status && !d.cmd_ready && !d.lower_apply,
               "expected exact public status before consuming the result");
        d.result_ready = 1;
        tick();
        d.result_ready = 0;
        quiet();
        expect(stats.result_pays == 1 && !d.busy, "public terminal was not paid exactly once");
    }
};

Stats positive() {
    Bench b("paid_prior_then_lower_apply_ack_and_public_hold");
    b.drive_command(kCommand);
    for (unsigned cycle = 0; cycle < 3; ++cycle) {
        b.quiet(); // Correct prior payload exists; no paid predecessor yet.
        b.tick();
    }
    b.book_prior();
    b.pay_command();
    for (unsigned cycle = 0; cycle < 3; ++cycle) {
        b.quiet();
        b.expect(b.lower_tuple() == kSource && b.old_binder(), "accepted tuple drifted when local READY was low");
        b.tick();
    }
    b.start_apply();
    b.tick(); // Even an earlier actual application is not proof of a changed binder.
    b.quiet();
    b.model_change();
    b.quiet(); // A raw state change is not a typed, paid acknowledgement.
    b.drive_ack(kSource);
    b.settle();
    b.expect(b.d.ack_ready && !b.d.result_valid, "matching checked ACK did not become payable before public success");
    b.tick();
    b.d.ack_valid = 0;
    b.settle();
    b.expect(b.d.result_valid && b.result() == Result{kCommand, kApplied, true, true},
             "held success did not preserve both tags, both sequences, exact window, and both class witnesses");
    for (unsigned cycle = 0; cycle < 7; ++cycle) {
        // Tear the current permission down only after the result is earned.
        if (cycle == 2U) {
            b.d.scope_current_safe = 0;
            b.d.hard_fault = 1;
        }
        b.tick();
    }
    b.retire(kApplied);
    b.drive_command(kCommand);
    b.quiet();
    b.tick();
    b.expect(b.stats.prior_pays == 1 && b.stats.cmd_pays == 1 && b.stats.apply_pulses == 1
             && b.stats.modeled_changes == 1 && b.stats.ack_pays == 1 && b.stats.result_held == 7
             && b.stats.applied_results == 1, "positive path did not observe the full one-shot hierarchy");
    return b.stats;
}

Stats non_ok_book() {
    Stats total;
    {
        Bench b("true_paid_p125_unsafe_even_with_a_matchable_raw_retained_lender");
        b.drive_command(kCommand);
        b.d.prior_status = kUnsafe;
        b.d.prior_paid = 1;
        b.quiet();
        b.tick();
        b.d.prior_paid = 0;
        for (unsigned cycle = 0; cycle < 5; ++cycle) {
            b.quiet();
            b.expect(!b.d.fault && !b.d.stopped && !b.d.busy && b.old_binder() && b.d.scope_current_safe,
                     "non-OK predecessor booked or poisoned an otherwise-safe exact raw scope");
            b.tick();
        }
        b.expect(b.stats.prior_pays == 1 && b.stats.command_blocked == 6 && b.stats.cmd_pays == 0
                 && b.stats.apply_pulses == 0 && b.stats.result_pays == 0, "unpaid or incorrectly admitted refusal case");
        total.add(b.stats);
    }
    {
        Bench b("typed_applied_with_forged_failed_held_mask");
        b.drive_command(kCommand);
        b.d.prior_failed_held = 3; // Different only in peer's raw retained membership.
        b.d.prior_paid = 1;
        b.quiet();
        b.tick();
        b.d.prior_paid = 0;
        b.quiet();
        b.expect(b.d.fault && b.d.stopped && b.old_binder() && b.stats.prior_pays == 1 && b.stats.cmd_pays == 0
                 && b.stats.apply_pulses == 0, "forged positive prior escaped raw-mask validation");
        total.add(b.stats);
    }
    return total;
}

Stats stale_command() {
    Stats total;
    for (const auto field : {0U, 1U, 2U, 3U}) {
        Bench b("one_stale_command_field_with_a_genuine_paid_prior");
        b.book_prior();
        Command bad = kCommand;
        switch (field) {
        case 0: bad.source.member_seq ^= DoubleWord{1}; break;
        case 1: bad.source.member_seq ^= DoubleWord{1} << 32U; break;
        case 2: bad.prior_tag ^= Word{1}; break;
        case 3: bad.maintenance_tag ^= Word{1}; break;
        default: throw std::logic_error("unused command corruption index");
        }
        b.d.lower_ready = 1;
        b.pay_command(bad);
        b.expect(b.d.result_valid && b.result() == Result{bad, kBadCommand, true, false}
                 && !b.d.lower_apply && !b.d.ack_ready && b.old_binder(),
                 "wrong sequence or tag did not produce an exact bounded denial without lower influence");
        b.tick();
        b.tick();
        b.retire(kBadCommand);
        b.drive_command(kCommand);
        b.quiet();
        b.tick();
        b.expect(b.stats.cmd_pays == 1 && b.stats.apply_pulses == 0 && b.stats.modeled_changes == 0
                 && b.stats.ack_pays == 0 && b.stats.bad_command_results == 1 && b.stats.result_held == 2
                 && !b.d.fault && b.old_binder(), "stale admin was retried, mutated the lower model, or issued success");
        total.add(b.stats);
    }
    return total;
}

Stats early_ack() {
    Stats total;
    {
        Bench b("exact_looking_ack_before_any_lower_apply");
        b.book_prior();
        b.pay_command();
        b.d.lower_ready = 1;
        b.drive_ack(kSource);
        b.quiet();
        b.tick();
        b.expect(b.d.fault && b.old_binder() && b.d.result_valid && b.result().status == kUnsafe,
                 "early ACK before apply did not block the pulse and produce a safe typed denial");
        b.retire(kUnsafe);
        b.expect(b.stats.apply_pulses == 0 && b.stats.ack_pays == 0 && b.stats.unsafe_results == 1,
                 "an early ACK paid or transformed the old modeled binder");
        total.add(b.stats);
    }
    {
        Bench b("exact_looking_ack_after_apply_while_old_raw_binder_remains_parked");
        b.book_prior();
        b.pay_command();
        b.start_apply();
        b.drive_ack(kSource);
        b.quiet();
        b.tick();
        b.expect(b.old_binder() && b.d.stopped && b.d.fault && b.stats.ack_pays == 0,
                 "exact-looking premature terminal was not refused before actual lower state evidence");
        b.model_change(); // The prior real apply is not undone; this old offered head cannot acquire credit later.
        b.quiet();
        b.tick();
        b.expect(b.new_binder() && b.d.stopped && b.d.fault && b.stats.ack_pays == 0
                 && b.stats.result_pays == 0 && b.stats.ack_blocked == 3,
                 "original prematurely offered head was retroactively credited or lowered custody was retracted");
        total.add(b.stats);
    }
    return total;
}

Stats malformed_ack() {
    Stats total;
    for (const auto field : {0U, 1U, 2U, 3U}) {
        Bench b("malformed_lower_ack_after_actual_apply_and_modeled_class_change");
        b.book_prior();
        b.pay_command();
        b.start_apply();
        b.model_change();
        Source payload = kSource;
        if (field == 0U) {
            payload.member_seq ^= DoubleWord{1} << 32U;
        }
        b.drive_ack(payload, field != 1U, field != 2U, field == 3U ? kUnsafe : kApplied);
        for (unsigned cycle = 0; cycle < 3; ++cycle) {
            b.quiet();
            b.tick();
        }
        b.expect(b.new_binder() && b.d.stopped && b.d.fault && b.stats.apply_pulses == 1
                 && b.stats.modeled_changes == 1 && b.stats.ack_pays == 0 && b.stats.ack_blocked == 3
                 && b.stats.result_pays == 0, "malformed ACK earned credit or undid an actual earlier application");
        total.add(b.stats);
    }
    return total;
}

Stats late_safety() {
    Stats total;
    for (const bool hard : {false, true}) {
        Bench b(hard ? "independent_hard_at_exact_lower_ack" : "current_safety_drop_at_exact_lower_ack");
        b.book_prior();
        b.pay_command();
        b.start_apply();
        b.model_change();
        b.drive_ack(kSource);
        // Assert a new fence before the edge; the complete held ACK remains exact.
        if (hard) {
            b.d.hard_fault = 1;
        } else {
            b.d.scope_current_safe = 0;
        }
        b.quiet();
        b.tick();
        b.expect(b.new_binder() && b.d.stopped && !b.d.fault && b.stats.apply_pulses == 1
                 && b.stats.modeled_changes == 1 && b.stats.ack_pays == 0 && b.stats.ack_blocked == 1,
                 "new current fence paid an otherwise exact ACK or invented an effect rollback");
        b.d.hard_fault = 0;
        b.d.scope_current_safe = 1;
        b.quiet();
        b.tick();
        b.quiet();
        b.expect(b.new_binder() && b.d.stopped && b.stats.ack_pays == 0 && b.stats.result_pays == 0,
                 "parked partial execution later acquired success from the old held ACK");
        total.add(b.stats);
    }
    return total;
}
} // namespace

int main(int argc, char** argv) {
    try {
        if (argc > 2) {
            throw std::invalid_argument("expected at most one exact P126 isolated DV mode");
        }
        const std::string_view mode = argc == 1 ? "" : argv[1];
        if (mode.empty()) {
            positive().report("applied");
        } else if (mode == "--prior-nonok") {
            non_ok_book().report("prior_nonok");
        } else if (mode == "--stale-command") {
            stale_command().report("stale_command");
        } else if (mode == "--early-ack") {
            early_ack().report("early_ack");
        } else if (mode == "--malformed-ack") {
            malformed_ack().report("malformed_ack");
        } else if (mode == "--late-safety") {
            late_safety().report("late_safety");
        } else {
            throw std::invalid_argument("unknown exact P126 isolated DV mode");
        }
    } catch (const std::exception& error) {
        std::cerr << "FAIL dxa_failed_source_binder_custody_owner: " << error.what() << '\n';
        return 1;
    }
    return 0;
}

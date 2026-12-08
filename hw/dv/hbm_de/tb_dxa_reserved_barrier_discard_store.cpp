// SPDX-License-Identifier: Apache-2.0
//
// Isolated real WCTL -> WSU -> physical stock barrier stores. Only the
// scheduler-side execute, active-warp/drain convention, and typed local
// clients are driven here. No group retirement, stock core, or HBM model.

#include "Vtb_dxa_reserved_barrier_discard_store_top.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>

namespace {
using Top = Vtb_dxa_reserved_barrier_discard_store_top;
constexpr unsigned Target = 3, Neighbor = 2, Hold = 8, ShortHold = 3;
constexpr uint64_t ExpectFlag = uint64_t(1) << 31;
enum class Normal { Expect, Arrive, Sync, Wait, TxDone };
enum class Case { WrongPhase, WrongSlot, Good, FreshBusy };
enum class State { Idle, Probe, Apply, Ack };

struct Row {
    bool valid = false, phase = false;
    unsigned mask = 0, count = 0, events = 0;
    bool operator==(const Row& b) const {
        return valid == b.valid && phase == b.phase && mask == b.mask
            && count == b.count && events == b.events;
    }
};

struct Ticket {
    uint32_t group, seq;
    unsigned role, slot;
    bool phase;
    bool operator==(const Ticket& b) const {
        return group == b.group && seq == b.seq && role == b.role && slot == b.slot && phase == b.phase;
    }
};

struct NormalOp {
    Normal kind;
    unsigned slot, operand;
    uint16_t pc;
    bool tx() const { return kind == Normal::TxDone; }
};
struct OrdinaryResult {
    uint16_t pc;
    bool phase;
};
struct Job {
    Ticket ticket;
    Case cut;
};

struct Count {
    unsigned cycles = 0, checks = 0, wctl = 0, wctl_results = 0, stock_phases = 0;
    unsigned ordinary = 0, txbar = 0, ram = 0, phase = 0, wake = 0;
    unsigned taken = 0, probes = 0, discard = 0, good = 0, denied = 0;
    unsigned held_good = 0, held_denied = 0, fresh_busy = 0;
};

class Bench {
public:
    explicit Bench(VerilatedContext& ctx);
    void label(const char* msg) { label_ = msg; }
    void scope(bool live) { d_.discard_scope_live = live; eval(); }
    void wctl(Normal kind, unsigned slot, unsigned operand);
    void txbar(unsigned slot);
    void quiet();
    void request(Ticket t, Case cut);
    void advance();
    void fight_at_apply();
    void hold_ack(unsigned n);
    void take_ack();
    void check_row(unsigned slot, Row wanted);
    void summary(bool busy);

private:
    void need(bool pass, const char* why) {
        ++n_.checks;
        if (!pass)
            throw std::runtime_error(std::string(label_) + " c" + std::to_string(n_.cycles) + ": " + why);
    }

    static unsigned index(unsigned slot) { return slot == Target ? 0 : 1; }
    void eval() { d_.clk = 0; d_.eval(); }
    void step();
    void sample();
    void observe_rows();
    void observe_channels();
    void plan_input();
    void apply_store();
    void set_txbar(unsigned slot);
    void clear_txbar();
    void drain_normal();

    Top d_;
    Count n_;
    const char* label_ = "reset";
    State state_ = State::Idle;
    std::array<Row, 2> rows_{};
    std::optional<Job> job_;
    std::optional<NormalOp> offered_, apply_;
    std::optional<OrdinaryResult> wctl_result_;
    std::optional<unsigned> unlock_;
    uint16_t pc_ = 0x110;
};

Bench::Bench(VerilatedContext& ctx) : d_(&ctx) {
    d_.reset = 1;
    d_.active_warps = 0;
    d_.wctl_valid = d_.wctl_arrive = d_.wctl_sync = d_.wctl_pc = 0;
    d_.wctl_rs1 = d_.wctl_rs2 = 0;
    d_.wctl_result_ready = 1;
    d_.txbar_valid = d_.txbar_slot = d_.txbar_done = 0;
    d_.discard_scope_live = 0;
    d_.discard_valid = d_.discard_ack_ready = 0;
    d_.discard_group_epoch = d_.discard_member_seq = d_.discard_role = 0;
    d_.discard_bar_slot = d_.discard_bar_phase = 0;
    for (unsigned i = 0; i < 3; ++i)
        step();
    d_.reset = 0;
    step();
    need(d_.discard_ready && !d_.raw_valid, "coordinated reset did not close stock slot validity");
}

void Bench::step() {
    eval();
    if (!d_.reset)
        sample();
    else
        need(!d_.discard_ready && !d_.discard_ack_valid && !d_.discard_probe_fire && !d_.discard_state_fire,
             "reset did not close typed discard pins");
    d_.clk = 1;
    d_.eval();
    eval();
    ++n_.cycles;
}

void Bench::observe_rows() {
    for (unsigned i = 0; i < rows_.size(); ++i) {
        const auto& e = rows_[i];
        const bool valid = (d_.raw_valid >> i) & 1;
        const bool phase = (d_.raw_phase >> i) & 1;
        need(valid == e.valid, "a stock RAM valid bit changed without an owned physical write");
        if (valid) {
            need(Row{valid, phase, d_.raw_mask[i], d_.raw_count[i], d_.raw_events[i]} == e,
                 "one of the two actual stock state/phase RAM slots changed outside the observed physical write");
        }
    }
    need(!d_.unexpected_shared_action, "unexpected actual global barrier, spawn, or warp-retire action");
}

void Bench::observe_channels() {
    const bool ack = state_ == State::Ack;
    need(bool(d_.discard_ready) == (state_ == State::Idle) && bool(d_.discard_ack_valid) == ack,
         "lower request or exact registered typed ACK escaped its active edition");
    need(!d_.discard_valid || (job_ && state_ == State::Idle), "fixture renewed a lower ownership record");
    if (ack) {
        need(job_.has_value(), "actual lower receipt lacked its original accepted request");
        const auto& job = *job_;
        const Ticket actual{d_.discard_ack_group_epoch, d_.discard_ack_member_seq, d_.discard_ack_role,
                            d_.discard_ack_bar_slot, bool(d_.discard_ack_bar_phase)};
        const bool good = job.cut == Case::Good;
        need(actual == job.ticket && d_.discard_ack_status == unsigned(!good)
             && bool(d_.discard_ack_state_write) == good && bool(d_.discard_ack_phase_unchanged) == good
             && !d_.discard_ack_wake,
             "held typed discard receipt changed original ticket, actual write, phase or no-wake evidence");
        if (d_.discard_ack_ready) {
            n_.good += unsigned(good);
            n_.denied += unsigned(!good);
            job_.reset();
            state_ = State::Idle;
        } else if (good) {
            ++n_.held_good;
        } else {
            ++n_.held_denied;
        }
    }
    need(bool(d_.unlock_valid) == bool(unlock_),
         "normal stock wake was omitted or a discard/refusal invented wake");
    if (unlock_) {
        need(d_.unlock_mask == *unlock_ && *unlock_ == 1, "actual local wake changed the original warp mask");
        unlock_.reset();
        ++n_.wake;
    }
}

void Bench::apply_store() {
    const bool probe = state_ == State::Probe;
    const bool proposed = state_ == State::Apply;
    const bool discard = proposed && job_->cut == Case::Good;
    const bool tx_apply = apply_ && apply_->tx();
    const bool wctl_apply = apply_ && !apply_->tx();
    const bool ordinary = tx_apply || wctl_apply;
    need(bool(d_.registered_wctl_apply) == wctl_apply && bool(d_.registered_txbar_apply) == tx_apply,
         "actual stock WCTL/TXBAR apply did not follow its specific earlier accepted ordinary request");
    need(bool(d_.discard_probe_fire) == probe && bool(d_.discard_state_fire) == discard,
         "ready, probe and exact original discard apply were not separate truthful edges");
    if (probe) {
        need(job_ && job_->ticket.slot == Target && d_.physical_state_raddr == Target
             && !ordinary && !d_.active_warps && !d_.normal_offer && d_.discard_scope_live,
             "owned probe did not read the actual quiet reserved state SRAM address");
        ++n_.probes;
    }

    need(bool(d_.physical_state_write) == (ordinary || discard)
         && bool(d_.physical_phase_write) == ordinary,
         "actual stock RAM write strobes do not match ordinary apply or discarded state-only commit");
    if (ordinary || discard) {
        const unsigned slot = ordinary ? apply_->slot : job_->ticket.slot;
        const auto old = rows_[index(slot)];
        Row next = old;
        next.valid = true;
        need(d_.physical_state_waddr == slot, "actual stock state write selected the wrong slot");
        if (discard) {
            need(old == Row{true, job_->ticket.phase, 0, 0, 1} && !d_.active_warps
                 && !d_.normal_offer && d_.discard_scope_live,
                 "actual selected slot was not exactly one unpaid event without any waiter");
            next.events = 0;
            ++n_.discard;
        } else if (apply_->kind == Normal::Expect) {
            next.events += apply_->operand;
        } else if (apply_->kind == Normal::Arrive) {
            need(apply_->operand == 1 && old.events && !old.mask && !old.count,
                 "test's original non-synchronous ARRIVE did not land on the intended pending event");
        } else if (apply_->kind == Normal::Wait) {
            need(old.events && old.phase == bool(apply_->operand) && !old.count && !old.mask,
                 "test's normal WAIT did not match the real new pending phase");
            next.mask = 1;
        } else if (apply_->kind == Normal::Sync) {
            need(!old.events && !old.count && !old.mask && apply_->operand == 1,
                 "initial actual phase-primer was not an ordinary local one-warp barrier");
            next.phase = !old.phase;
            unlock_ = 1;
        } else {
            need(apply_->tx() && old.events && !old.count,
                 "normal typed TXBAR was not owed by previously accepted real stock EXPECT");
            --next.events;
            if (!next.events) {
                need(old.mask == 1, "test tried to claim a wake without a true earlier waiter");
                next.mask = 0;
                next.phase = !old.phase;
                unlock_ = old.mask;
            }
        }
        need(bool(d_.selected_state_valid) == old.valid && bool(d_.selected_phase) == old.phase
             && d_.selected_mask == old.mask && d_.selected_count == old.count && d_.selected_events == old.events,
             "physical selected read/registered old state did not match independently earned row");
        need(d_.state_wmask == next.mask && d_.state_wcount == next.count && d_.state_wevents == next.events,
             "actual RAM write data lost the selected mask/count/event semantics");
        if (ordinary) {
            need(d_.physical_phase_waddr == slot && bool(d_.physical_phase_wdata) == next.phase,
                 "actual ordinary phase write did not follow stock local barrier semantics");
            ++n_.phase;
            ++n_.ordinary;
        }
        ++n_.ram;
        rows_[index(slot)] = next;
    }
    apply_.reset();

    if (proposed) {
        need(job_ && job_->ticket.slot == Target, "actual APPLY did not follow owned target PROBE");
        if (job_->cut == Case::WrongPhase)
            need(d_.selected_state_valid && bool(d_.selected_phase) != job_->ticket.phase
                 && d_.selected_events == 1 && !d_.selected_mask && !d_.selected_count,
                 "wrong-phase refusal was not isolated against the otherwise real valid stalled event");
        if (job_->cut == Case::FreshBusy) {
            need(d_.normal_offer && d_.txbar_valid && d_.txbar_ready
                 && d_.txbar_slot == Neighbor && !d_.normal_fire && !d_.active_warps
                 && d_.discard_scope_live && !ordinary && !d_.unlock_valid,
                 "fresh-busy refusal did not isolate a true new ordinary TXBAR at APPLY");
            ++n_.fresh_busy;
        }
        state_ = State::Ack;
    } else if (probe) {
        state_ = State::Apply;
    }
}

void Bench::plan_input() {
    const bool wf = d_.wctl_valid && d_.wctl_ready;
    const bool tf = d_.txbar_valid && d_.txbar_ready;
    need(bool(d_.normal_fire) == wf && bool(d_.normal_offer) == (wf || d_.txbar_valid)
         && !(wf && tf) && bool(offered_) == bool(wf || tf),
         "fixture operation did not enter the actual stock requester exactly once");
    if (offered_) {
        const auto op = *offered_;
        const auto& old = rows_[index(op.slot)];
        need(op.slot == Target || op.slot == Neighbor, "fixture addressed an unrelated bank slot");
        if (wf) {
            const bool event = op.kind == Normal::Expect, arrive = op.kind == Normal::Arrive;
            const bool sync = op.kind == Normal::Sync;
            const bool wants = event || arrive;
            need(d_.active_warps == 1 && !op.tx() && !wctl_result_ && d_.normal_kind == 0
                 && !d_.normal_wid && d_.normal_slot == op.slot && d_.normal_id == op.slot
                 && d_.normal_size_m1 == op.operand - 1 && bool(d_.normal_event) == event
                 && !d_.normal_global && bool(d_.normal_arrive) == (arrive || sync)
                 && bool(d_.normal_sync) == sync && bool(d_.normal_phase) == (event || (op.operand & 1))
                 && bool(d_.normal_has_rsp) == wants && bool(d_.normal_phase_valid) == wants
                 && (!wants || bool(d_.normal_rsp_phase) == old.phase),
                 "normal real WCTL did not produce the exact accepted original BAR/phase transaction");
            ++n_.wctl;
            n_.stock_phases += unsigned(wants);
            wctl_result_ = OrdinaryResult{op.pc, wants && old.phase};
        } else {
            need(tf && op.tx() && d_.txbar_slot == op.slot && d_.txbar_done && old.valid && old.events,
                 "the ordinary TXBAR was not genuinely accepted for a previously armed slot");
            ++n_.txbar;
        }
        apply_ = op;
        offered_.reset();
    } else {
        need(!d_.normal_phase_valid, "an unowned normal response supplied synthetic barrier phase");
    }
    if (d_.wctl_result_valid) {
        need(wctl_result_ && d_.wctl_result_ready && d_.wctl_result_pc == wctl_result_->pc
             && d_.wctl_result_data == uint64_t(wctl_result_->phase),
             "the true stock execute result lost its original identity/phase");
        ++n_.wctl_results;
        wctl_result_.reset();
    }
}

void Bench::sample() {
    observe_rows();
    observe_channels();
    const bool collision = (d_.wctl_valid || d_.txbar_valid) && bool(apply_);
    need(!collision, "fixture overlapped unrelated normal requests rather than testing the intended priority cut");
    apply_store();
    plan_input();
    if (d_.discard_valid) {
        need(job_ && state_ == State::Idle && d_.discard_ready && d_.discard_scope_live
             && !d_.normal_offer && !d_.active_warps,
             "typed lower intake was not a genuine quiet accepted ticket");
        const auto& t = job_->ticket;
        need(t == Ticket{d_.discard_group_epoch, d_.discard_member_seq, d_.discard_role,
                        d_.discard_bar_slot, bool(d_.discard_bar_phase)},
             "fixture substituted or did not hold the original full discard input");
        state_ = job_->cut == Case::WrongSlot ? State::Ack : State::Probe;
        ++n_.taken;
    }
}

void Bench::drain_normal() {
    for (unsigned i = 0; i < 12 && (apply_ || wctl_result_ || unlock_); ++i)
        step();
    need(!offered_ && !apply_ && !wctl_result_ && !unlock_,
         "actual independent stock ordinary operation/result or wake did not settle");
}

void Bench::wctl(Normal kind, unsigned slot, unsigned operand) {
    need(kind != Normal::TxDone && operand && !apply_ && !offered_ && !wctl_result_ && !unlock_,
         "fixture is not issuing a single new real stock WCTL BAR");
    d_.active_warps = 1;
    offered_ = NormalOp{kind, slot, operand, ++pc_};
    d_.wctl_pc = pc_;
    d_.wctl_arrive = kind == Normal::Expect || kind == Normal::Arrive;
    d_.wctl_sync = kind == Normal::Sync;
    d_.wctl_rs1 = uint64_t(slot) << 8;
    d_.wctl_rs2 = operand | (kind == Normal::Expect ? ExpectFlag : 0);
    d_.wctl_valid = 1;
    step();
    d_.wctl_valid = 0;
    eval();
    drain_normal();
}

void Bench::set_txbar(unsigned slot) {
    need(!apply_ && !offered_ && !d_.wctl_valid && !d_.txbar_valid,
         "fixture offered an overlapping new stock TXBAR completion");
    offered_ = NormalOp{Normal::TxDone, slot, 0, 0};
    d_.txbar_slot = slot;
    d_.txbar_done = 1;
    d_.txbar_valid = 1;
    eval();
}

void Bench::clear_txbar() {
    need(!offered_, "could not withdraw genuinely unaccepted stock TXBAR");
    d_.txbar_valid = 0;
    eval();
}

void Bench::txbar(unsigned slot) {
    set_txbar(slot);
    step();
    clear_txbar();
    drain_normal();
}

void Bench::quiet() {
    need(!offered_ && !apply_ && !wctl_result_ && !unlock_ && !d_.wctl_valid && !d_.txbar_valid,
         "cannot declare old ordinary transport quiet while a real request/result is owed");
    d_.active_warps = 0;
    step();
}

void Bench::request(Ticket t, Case cut) {
    need(state_ == State::Idle && !job_ && !d_.discard_valid && !d_.discard_ack_ready && !d_.active_warps
         && !offered_ && !apply_ && !wctl_result_ && !unlock_,
         "test tried to place a new discard before the earlier private/ordinary transport paid");
    job_ = Job{t, cut};
    d_.discard_group_epoch = t.group;
    d_.discard_member_seq = t.seq;
    d_.discard_role = t.role;
    d_.discard_bar_slot = t.slot;
    d_.discard_bar_phase = t.phase;
    d_.discard_valid = 1;
    step();
    d_.discard_valid = 0;
    eval();
    need(state_ != State::Idle, "test did not accept the original typed lower record");
}

void Bench::advance() {
    for (unsigned i = 0; i < 2 && state_ != State::Ack; ++i)
        step();
    need(state_ == State::Ack && d_.discard_ack_valid, "actual typed lower answer never registered");
}

void Bench::fight_at_apply() {
    need(state_ == State::Probe && job_ && job_->cut == Case::FreshBusy,
         "busy test is not between exact accepted probe and apply");
    step(); // Real reserved-slot physical SRAM read was qualified in PROBE.
    need(state_ == State::Apply && !d_.active_warps && !d_.normal_offer && !d_.registered_txbar_apply,
         "fixture did not reach a clean APPLY edge before the fresh blocker");
    set_txbar(Neighbor);
    step(); // A genuine fresh ordinary TXBAR handshakes before its registered apply.
    clear_txbar();
    need(state_ == State::Ack && d_.discard_ack_valid && apply_ && apply_->tx(),
         "fresh normal offer did not leave actual ordinary work and a separate registered refusal");
}

void Bench::hold_ack(unsigned n) {
    need(state_ == State::Ack && d_.discard_ack_valid && !d_.discard_ack_ready,
         "fixture tried to backpressure a nonexistent completed receipt");
    for (unsigned i = 0; i < n; ++i)
        step();
}

void Bench::take_ack() {
    need(state_ == State::Ack && d_.discard_ack_valid && !d_.discard_ack_ready,
         "fixture paid a nonexistent completed discard receipt");
    d_.discard_ack_ready = 1;
    step();
    d_.discard_ack_ready = 0;
    eval();
    need(state_ == State::Idle && !d_.discard_ack_valid && d_.discard_ready,
         "distinct original receipt did not retire at its actual acceptance edge");
}

void Bench::check_row(unsigned slot, Row wanted) {
    need(rows_[index(slot)] == wanted, "independently modeled selected stock word does not meet the requested witness");
    observe_rows();
}

void Bench::summary(bool busy) {
    for (unsigned i = 0; i < ShortHold; ++i)
        step();
    need(state_ == State::Idle && !job_ && !offered_ && !apply_ && !unlock_ && !wctl_result_
         && !d_.discard_ack_valid && !d_.unlock_valid && !d_.active_warps,
         "test left unexplained stock state, lower receipt or normal wake work live");
    need(n_.wctl == (busy ? 4u : 8u) && n_.wctl_results == n_.wctl
         && n_.stock_phases == (busy ? 3u : 6u) && n_.txbar == 1
         && n_.ordinary == n_.wctl + n_.txbar && n_.phase == n_.ordinary
         && n_.ram == n_.ordinary + unsigned(!busy) && n_.wake == (busy ? 1u : 2u)
         && n_.taken == (busy ? 1u : 3u) && n_.probes == (busy ? 1u : 2u)
         && n_.discard == unsigned(!busy) && n_.good == unsigned(!busy) && n_.denied == (busy ? 1u : 2u)
         && (busy ? n_.held_good == 0 : n_.held_good >= Hold)
         && n_.held_denied == (busy ? Hold : 2 * Hold) && n_.fresh_busy == unsigned(busy),
         "native accepted WCTL, state/phase WRITE, discard/probe/ACK or wake ledgers diverged");
    std::cout << "PASS dxa_reserved_barrier_discard_store_" << (busy ? "fresh_busy" : "directed")
              << " checks=" << n_.checks << " cycles=" << n_.cycles
              << " wctl=" << n_.wctl << " wctl_results=" << n_.wctl_results
              << " normal_phases=" << n_.stock_phases << " txbar=" << n_.txbar
              << " ordinary_apply=" << n_.ordinary << " ram_writes=" << n_.ram
              << " phase_writes=" << n_.phase << " normal_wakes=" << n_.wake
              << " discard_taken=" << n_.taken << " discard_probes=" << n_.probes
              << " discard_writes=" << n_.discard << " applied_receipts=" << n_.good
              << " refused_receipts=" << n_.denied << " held_applied=" << n_.held_good
              << " held_refused=" << n_.held_denied << " fresh_busy=" << n_.fresh_busy << '\n';
    d_.final();
}

void exercise(Bench& b, bool busy) {
    b.label("prime_nonzero_phase_then_actual_EXPECT_and_ARRIVE");
    b.wctl(Normal::Sync, Target, 1);
    b.check_row(Target, {true, true, 0, 0, 0});
    b.wctl(Normal::Expect, Target, 1);
    b.wctl(Normal::Arrive, Target, 1);
    b.check_row(Target, {true, true, 0, 0, 1});

    b.label("distinct_real_neighbor_row_before_any_discard");
    b.wctl(Normal::Expect, Neighbor, busy ? 2 : 1);
    b.check_row(Neighbor, {true, false, 0, 0, busy ? 2u : 1u});
    b.quiet();
    b.scope(true);

    if (busy) {
        b.label("fresh_neighbor_stock_TXBAR_wins_exact_reserved_APPLY");
        b.request({0xa27103ff, 0x82001131, 0, Target, true}, Case::FreshBusy);
        b.fight_at_apply();
        b.hold_ack(Hold);
        b.check_row(Target, {true, true, 0, 0, 1});
        b.check_row(Neighbor, {true, false, 0, 0, 1});
        b.take_ack();
    } else {
        b.label("wrong_phase_probes_actual_armed_row_but_never_writes");
        b.request({0x92101182, 0x91493331, 0, Target, false}, Case::WrongPhase);
        b.advance();
        b.hold_ack(Hold);
        b.take_ack();
        b.check_row(Target, {true, true, 0, 0, 1});

        b.label("true_neighbor_event_never_grants_wrong_slot_authority");
        b.request({0x93101182, 0x92493331, 0, Neighbor, false}, Case::WrongSlot);
        b.advance();
        b.hold_ack(Hold);
        b.take_ack();
        b.check_row(Target, {true, true, 0, 0, 1});
        b.check_row(Neighbor, {true, false, 0, 0, 1});

        b.label("one_actual_zero_state_write_no_phase_write_or_unlock");
        b.request({0x94101182, 0x93493331, 0, Target, true}, Case::Good);
        b.advance();
        b.check_row(Target, {true, true, 0, 0, 0});
        b.scope(false);
        b.hold_ack(Hold / 2);
        b.label("applied_ACK_held_through_scope_loss_and_independent_stock_work");
        b.wctl(Normal::Expect, Neighbor, 1);
        b.hold_ack(Hold / 2);
        b.take_ack();
        b.check_row(Target, {true, true, 0, 0, 0});
        b.check_row(Neighbor, {true, false, 0, 0, 2});

        b.label("later_normal_local_EXPECT_ARRIVE_WAIT_and_true_stock_TXBAR_wake");
        b.wctl(Normal::Expect, Target, 1);
        b.wctl(Normal::Arrive, Target, 1);
        b.wctl(Normal::Wait, Target, 1);
        b.check_row(Target, {true, true, 1, 0, 1});
        b.txbar(Target);
        b.check_row(Target, {true, false, 0, 0, 0});
        b.check_row(Neighbor, {true, false, 0, 0, 2});
    }
    b.scope(false);
    b.quiet();
    b.summary(busy);
}
} // namespace

int main(int argc, char** argv) {
    const bool busy = argc == 2 && std::string_view(argv[1]) == "--fresh-busy";
    try {
        if (argc != 1 && !busy)
            throw std::runtime_error("usage: tb_dxa_reserved_barrier_discard_store [--fresh-busy]");
        VerilatedContext ctx;
        ctx.commandArgs(argc, argv);
        ctx.assertOn(true);
        Bench b(ctx);
        exercise(b, busy);
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "FAIL dxa_reserved_barrier_discard_store " << e.what() << '\n';
        return 1;
    }
}

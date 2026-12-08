// SPDX-License-Identifier: Apache-2.0
//
// Isolated optional failed-source revoke of the real P111 audit observer.
// Observed final c0 accepts, ordered lender proof, and external guard
// replies are BFMs here. Qualification/revocation/ACK are actual RTL.

#include "VVX_dxa_v2_guarded_resident_upload_verify_failed_revoke.h"
#include "verilated.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>

namespace {
using Top = VVX_dxa_v2_guarded_resident_upload_verify_failed_revoke;
using Beat = std::array<uint32_t, 16>;
constexpr unsigned A = 0, B = 1, Both = 3, Hold = 8, Short = 3;
constexpr std::array<uint32_t, 2> Bases{0x3000, 0x3080};
constexpr std::array<uint32_t, 2> Epochs{0x91310010, 0xa6220020};
constexpr uint32_t Group = 0xf3030100;
constexpr uint64_t Full = UINT64_MAX;
constexpr unsigned bit(unsigned s) { return 1u << s; }
constexpr uint32_t beat_addr(unsigned slot, unsigned half) { return (Bases[slot] >> 6) + half; }
constexpr uint32_t lane64(uint64_t a, unsigned s) { return uint32_t(a >> (32 * s)); }
constexpr uint64_t insert(uint64_t a, unsigned s, uint32_t x) {
    const unsigned off = 32 * s;
    return (a & ~(uint64_t(UINT32_MAX) << off)) | (uint64_t(x) << off);
}

enum class Stage { Idle, Offer, Wait, Between, Report };
enum class Mode { Directed, Healthy, PeerRelease, WrongPeer, WrongEpoch, WrongGroup, WideRange };

struct Revoke {
    unsigned slot;
    uint32_t source, group, base, end;
    bool operator==(const Revoke& b) const {
        return slot == b.slot && source == b.source && group == b.group && base == b.base && end == b.end;
    }
};
constexpr Revoke selected(unsigned s) { return {s, Epochs[s], Group, Bases[s], Bases[s] + 128}; }
struct Read {
    uint32_t beat;
    unsigned tag;
    bool operator==(const Read& b) const { return beat == b.beat && tag == b.tag; }
};
struct Upload {
    unsigned slot, half;
    Beat data;
};
struct Slot {
    bool live = false, qualified = false, revoked = false;
    uint32_t epoch = 0;
    unsigned captured = 0;
    std::array<Beat, 2> data{};
};

Beat pattern(unsigned s, unsigned h) {
    Beat b{};
    for (unsigned i = 0; i < 64; ++i)
        b[i / 4] |= uint32_t(uint8_t((0x41 + 31 * i + 5 * (i / 7)) ^ (0x27 + s * 53 + h * 77)))
            << (8 * (i % 4));
    return b;
}
template<typename W> Beat peek(const W& w) {
    Beat b{};
    for (std::size_t i = 0; i < b.size(); ++i)
        b[i] = w[i];
    return b;
}
template<typename W> void drive(W& w, const Beat& b) {
    for (std::size_t i = 0; i < b.size(); ++i)
        w[i] = b[i];
}

struct Count {
    unsigned checks = 0, cycles = 0, armed = 0, writes = 0, commands = 0, report = 0;
    unsigned guard = 0, returned = 0, guard_hold = 0, debt_hold = 0, report_hold = 0, release = 0;
    unsigned revoke = 0, verify = 0, ack = 0, ack_hold = 0, peer_arm = 0, peer_release = 0;
    unsigned raw_audit = 0, blocked_active = 0;
    unsigned scope_low = 0, hard_hold = 0, bad_hold = 0, reaudit_block = 0;
};

class Bench {
public:
    Bench();
    void label(const char* text) { label_ = text; }
    void arm(unsigned slot);
    void upload(unsigned slot);
    void begin_audit(unsigned slot);
    void traverse_audit();
    void pay_report();
    void audit(unsigned slot) { begin_audit(slot); traverse_audit(); pay_report(); }
    void quarantine(unsigned mask) { d_.fill_quarantined = mask; eval(); }
    void gates(bool live, bool hard = false);
    void preview(Revoke r, bool ready);
    void present(Revoke r);
    void hold_revoke(unsigned n);
    void take_revoke();
    void hold_ack(unsigned n);
    void take_ack();
    void reject_reaudit();
    void release(unsigned slot);
    void check(unsigned live, unsigned qualified, unsigned revoked);
    void finish(Mode mode);

private:
    void need(bool pass, const char* reason) {
        ++n_.checks;
        if (!pass)
            throw std::runtime_error(std::string(label_) + " c" + std::to_string(n_.cycles) + ": " + reason);
    }
    void eval() { d_.clk = 0; d_.eval(); }
    void tick();
    void sample();
    void observe_revoke();
    void observe_audit();
    void observe_lender();
    void guard_half();
    void put_revoke(Revoke r);
    Revoke actual_revoke() const;
    Revoke actual_ack() const;
    unsigned live_mask() const;
    unsigned qualified_mask() const;
    unsigned revoked_mask() const;
    uint64_t epochs(bool qualified_only = false) const;
    bool owned(unsigned s) const;
    bool available(unsigned s) const;
    unsigned read_tag() const;

    VerilatedContext ctx_;
    Top d_{&ctx_};
    Count n_;
    const char* label_ = "reset";
    Stage state_ = Stage::Idle;
    std::array<Slot, 2> slot_{};
    std::optional<Upload> c0_;
    std::optional<unsigned> audit_offer_, audit_slot_;
    std::optional<Read> issued_;
    std::optional<Beat> lower_;
    unsigned half_ = 0, reads_ = 0, paid_ = 0;
    std::optional<Revoke> revoke_head_, revoke_done_;
    bool revoke_valid_ = false, verifying_ = false, ack_valid_ = false;
    unsigned before_ = 0, after_ = 0;
};

Bench::Bench() {
    ctx_.assertOn(true);
    d_.reset = 1;
    d_.media_open = 0;
    d_.common_transport_fault = d_.source_transport_fault = 0;
    d_.fill_arm_fire = d_.fill_arm_epoch = d_.fill_lease_active = d_.fill_lease_epoch = 0;
    d_.fill_source_prepared = d_.fill_source_b_paid = d_.fill_source_write_paid_mask = 0;
    d_.fill_quarantined = d_.fill_checked_release_fire = 0;
    d_.bulk_aw_active = d_.bulk_aw_window = d_.c0_write_fire = 0;
    d_.c0_write_op = 0;
    d_.c0_write_beat = 0;
    d_.c0_write_strobe = 0;
    drive(d_.c0_write_data, {});
    d_.audit_cmd_valid = d_.audit_cmd_slot = d_.audit_cmd_source_epoch = d_.audit_rsp_ready = 0;
    d_.guard_req_ready = d_.guard_rsp_valid = d_.guard_rsp_op = d_.guard_rsp_tag = 0;
    d_.guard_rsp_corrected = d_.guard_rsp_error = 0;
    drive(d_.guard_rsp_data, {});
    d_.revoke_valid = d_.revoke_scope_live = d_.revoke_hard_fault = d_.revoke_ack_ready = 0;
    d_.revoke_scope_slot = B;
    d_.revoke_scope_group_epoch = Group;
    put_revoke(selected(B));
    for (unsigned i = 0; i < 3; ++i)
        tick();
    d_.reset = 0;
    d_.media_open = 1;
    tick();
}

unsigned Bench::live_mask() const {
    return unsigned(slot_[A].live) | (unsigned(slot_[B].live) << 1);
}
unsigned Bench::qualified_mask() const {
    return unsigned(slot_[A].qualified) | (unsigned(slot_[B].qualified) << 1);
}
unsigned Bench::revoked_mask() const {
    return unsigned(slot_[A].revoked) | (unsigned(slot_[B].revoked) << 1);
}
uint64_t Bench::epochs(bool qualified_only) const {
    uint64_t e = 0;
    for (unsigned s = 0; s < 2; ++s)
        if (!qualified_only || slot_[s].qualified)
            e = insert(e, s, slot_[s].epoch);
    return e;
}
bool Bench::owned(unsigned s) const {
    return slot_[s].live && (d_.fill_lease_active & bit(s)) && lane64(d_.fill_lease_epoch, s) == slot_[s].epoch;
}
bool Bench::available(unsigned s) const {
    return owned(s) && (d_.fill_source_prepared & bit(s)) && (d_.fill_source_b_paid & bit(s))
        && ((d_.fill_source_write_paid_mask >> (2 * s)) & Both) == Both
        && !(d_.fill_quarantined & bit(s)) && !(d_.fill_checked_release_fire & bit(s))
        && slot_[s].captured == Both && !slot_[s].qualified && !slot_[s].revoked;
}
unsigned Bench::read_tag() const {
    return ((slot_[*audit_slot_].epoch << 2) | (*audit_slot_ << 1) | half_) & 0xff;
}
Revoke Bench::actual_revoke() const {
    return {d_.revoke_slot, d_.revoke_source_epoch, d_.revoke_group_epoch,
            d_.revoke_source_base, d_.revoke_source_end};
}
Revoke Bench::actual_ack() const {
    return {d_.revoke_ack_slot, d_.revoke_ack_source_epoch, d_.revoke_ack_group_epoch,
            d_.revoke_ack_source_base, d_.revoke_ack_source_end};
}
void Bench::put_revoke(Revoke r) {
    d_.revoke_slot = r.slot;
    d_.revoke_source_epoch = r.source;
    d_.revoke_group_epoch = r.group;
    d_.revoke_source_base = r.base;
    d_.revoke_source_end = r.end;
}

void Bench::tick() {
    eval();
    const unsigned arm = d_.fill_arm_fire, release = d_.fill_checked_release_fire;
    if (!d_.reset) {
        sample();
    } else {
        need(!d_.guard_req_valid && !d_.audit_rsp_valid && !d_.revoke_ready && !d_.revoke_ack_valid
             && !d_.revoke_record_live && !d_.qualified_source && !d_.revoked_source,
             "reset left old upload verification or revocation authority");
    }
    ctx_.timeInc(1);
    d_.clk = 1;
    d_.eval();
    // Same-edge stand-in for the original registered lender, only on the
    // explicit observed arm/release pulses. Never on audit/revoke/ACK.
    for (unsigned s = 0; s < 2; ++s) {
        if (arm & bit(s)) {
            d_.fill_lease_active |= bit(s);
            d_.fill_lease_epoch = insert(d_.fill_lease_epoch, s, lane64(d_.fill_arm_epoch, s));
        }
        if (release & bit(s)) {
            d_.fill_lease_active &= ~bit(s);
            d_.fill_lease_epoch = insert(d_.fill_lease_epoch, s, 0);
            d_.fill_source_prepared &= ~bit(s);
            d_.fill_source_b_paid &= ~bit(s);
            d_.fill_source_write_paid_mask &= ~(Both << (2 * s));
        }
    }
    ctx_.timeInc(1);
    eval();
    ++n_.cycles;
}

void Bench::observe_revoke() {
    const auto r = actual_revoke();
    const auto& s = slot_[r.slot];
    const bool exact = r.slot == d_.revoke_scope_slot && r.group && r.group == d_.revoke_scope_group_epoch
        && r.source && r.source == s.epoch && r.base == Bases[r.slot] && r.end == Bases[r.slot] + 128;
    const bool safe = d_.revoke_scope_live && !d_.revoke_hard_fault;
    const bool eligible = exact && owned(r.slot) && s.qualified && !s.revoked && (d_.fill_quarantined & bit(r.slot));
    const bool quiet = state_ == Stage::Idle && !audit_offer_ && !lower_ && !c0_
        && !d_.fill_arm_fire && !d_.fill_checked_release_fire;
    const bool ready = eligible && quiet && safe && !verifying_ && !ack_valid_;
    const bool take = revoke_valid_ && ready;
    need(bool(d_.revoke_valid) == revoke_valid_ && (!revoke_head_ || r == *revoke_head_)
         && bool(d_.revoke_ready) == ready && bool(d_.revoke_taken) == take,
         "private revoke paid a wrong/currently unsafe scope or failed the exact independent readiness");
    need(bool(d_.revoke_ack_valid) == ack_valid_ && !d_.revoke_integrity_fault,
         "real lower ACK did not follow separate verified old slot update");
    if (ack_valid_) {
        need(revoke_done_ && actual_ack() == *revoke_done_ && d_.revoke_ack_before_mask == before_
             && d_.revoke_ack_after_mask == after_ && !d_.revoke_ack_status
             && after_ == qualified_mask() && revoked_mask() == bit(B),
             "held ACK changed full original scope or proved a different qualification transition");
        if (!d_.revoke_ack_ready)
            ++n_.ack_hold;
    }
    if (revoke_valid_) {
        if (eligible && safe && state_ == Stage::Idle && !audit_offer_ && !lower_ && !c0_) {
            if (d_.fill_arm_fire == bit(A))
                ++n_.peer_arm;
            if (d_.fill_checked_release_fire == bit(A))
                ++n_.peer_release;
        }
        if (eligible && safe && state_ == Stage::Idle && audit_offer_)
            ++n_.raw_audit;
        if (eligible && safe && state_ != Stage::Idle)
            ++n_.blocked_active;
        if (eligible && quiet && !d_.revoke_scope_live)
            ++n_.scope_low;
        if (eligible && quiet && d_.revoke_hard_fault)
            ++n_.hard_hold;
        if (!exact)
            ++n_.bad_hold;
    }
    if (take) {
        need(r.slot == B && before_ == 0 && qualified_mask() == Both
             && revoked_mask() == 0 && live_mask() == Both,
             "fixture did not take the one old failed B revoke with both qualified records retained");
        before_ = qualified_mask();
        revoke_done_ = r;
        slot_[B].qualified = false;
        slot_[B].revoked = true;
        verifying_ = true;
        ++n_.revoke;
    } else if (verifying_) {
        need(revoke_done_ && slot_[B].revoked && slot_[B].live && slot_[B].epoch == revoke_done_->source
             && qualified_mask() == bit(A) && slot_[A].live && slot_[A].epoch == Epochs[A],
             "verification phase lost the real old selected or peer identity");
        after_ = qualified_mask();
        verifying_ = false;
        ack_valid_ = true;
        ++n_.verify;
    } else if (ack_valid_ && d_.revoke_ack_ready) {
        ack_valid_ = false;
        ++n_.ack;
    }
}

void Bench::observe_audit() {
    const bool active = state_ != Stage::Idle, offer = state_ == Stage::Offer;
    const bool owed = state_ == Stage::Wait, report = state_ == Stage::Report;
    const unsigned requested = d_.audit_cmd_slot;
    const bool cmd_ready = !active && d_.media_open && available(requested)
        && d_.audit_cmd_source_epoch == slot_[requested].epoch;
    need(bool(d_.audit_active) == active && bool(d_.audit_guard_owed) == owed
         && bool(d_.guard_req_valid) == offer && bool(d_.audit_rsp_valid) == report
         && bool(d_.audit_cmd_ready) == cmd_ready && bool(d_.audit_cmd_valid) == bool(audit_offer_)
         && (!audit_offer_ || (*audit_offer_ == requested && d_.audit_cmd_source_epoch == slot_[requested].epoch)),
         "genuine original audit command, debt, qualified report or revoked eligibility was misrepresented");
    if (audit_offer_ && slot_[requested].revoked) {
        need(owned(requested) && !slot_[requested].qualified && !(d_.fill_quarantined & bit(requested))
             && slot_[requested].captured == Both && (d_.fill_source_b_paid & bit(requested))
             && (d_.fill_source_prepared & bit(requested)) && !cmd_ready,
             "revoked denial was masked by unrelated quarantine, missing proof or missing original bytes");
        ++n_.reaudit_block;
    }
    if (offer) {
        need(audit_slot_ && !issued_ && !d_.guard_req_op && d_.guard_req_beat == beat_addr(*audit_slot_, half_)
             && d_.guard_req_tag == read_tag() && !d_.guard_req_strobe && peek(d_.guard_req_data) == Beat{},
             "actual held original READ lost exact half, full physical beat, tag or READ-only operands");
        if (!d_.guard_req_ready)
            ++n_.guard_hold;
    }
    if (owed && !lower_)
        ++n_.debt_hold;
    need(bool(d_.guard_rsp_valid) == bool(lower_), "modeled guard did not keep original valid through settlement");
    if (lower_) {
        need(owed && issued_ && audit_slot_ && d_.guard_rsp_ready && !d_.guard_rsp_op && !d_.guard_rsp_error
             && !d_.guard_rsp_corrected && d_.guard_rsp_tag == issued_->tag
             && *lower_ == slot_[*audit_slot_].data[half_] && peek(d_.guard_rsp_data) == *lower_,
             "actual prior guard debt did not accept the exact clean modeled original data/tag");
    }
    if (report) {
        need(audit_slot_ && reads_ == Both && paid_ == Both && d_.audit_rsp_slot == *audit_slot_
             && d_.audit_rsp_source_epoch == slot_[*audit_slot_].epoch && !d_.audit_rsp_status
             && d_.audit_rsp_match_mask == Both && d_.audit_rsp_issued_mask == Both
             && d_.audit_rsp_paid_mask == Both && d_.audit_rsp_prefix_bytes == 128
             && !d_.audit_rsp_fault_beat_valid && !d_.audit_rsp_fault_beat && !slot_[*audit_slot_].qualified,
             "exact held good original report changed prefix/result or granted eligibility before accepted report");
        if (!d_.audit_rsp_ready)
            ++n_.report_hold;
    }

    if (audit_offer_ && cmd_ready) {
        audit_slot_ = *audit_offer_;
        audit_offer_.reset();
        state_ = Stage::Offer;
        half_ = reads_ = paid_ = 0;
        ++n_.commands;
    } else if (offer && d_.guard_req_ready) {
        issued_ = Read{d_.guard_req_beat, d_.guard_req_tag};
        need(!(reads_ & bit(half_)), "guard repeated actual issued half");
        reads_ |= bit(half_);
        state_ = Stage::Wait;
        ++n_.guard;
    } else if (owed && lower_) {
        need(!(paid_ & bit(half_)), "guard paid same real original half twice");
        paid_ |= bit(half_);
        lower_.reset();
        issued_.reset();
        state_ = half_ ? Stage::Report : Stage::Between;
        ++n_.returned;
    } else if (state_ == Stage::Between) {
        need(!half_ && reads_ == 1 && paid_ == 1, "upper guard read was not sequenced after real lower pay");
        half_ = 1;
        state_ = Stage::Offer;
    } else if (report && d_.audit_rsp_ready) {
        slot_[*audit_slot_].qualified = true;
        audit_slot_.reset();
        state_ = Stage::Idle;
        ++n_.report;
    }
}

void Bench::observe_lender() {
    for (unsigned s = 0; s < 2; ++s) {
        auto& r = slot_[s];
        if (d_.fill_arm_fire & bit(s)) {
            need(!r.live && !(d_.fill_lease_active & bit(s)) && !(d_.fill_checked_release_fire & bit(s))
                 && lane64(d_.fill_arm_epoch, s) == Epochs[s] && Epochs[s] > r.epoch,
                 "modeled physical arm was not exactly for a fresh original record");
            r.live = true;
            r.epoch = Epochs[s];
            r.captured = 0;
            ++n_.armed;
        } else if (d_.fill_checked_release_fire & bit(s)) {
            need(r.live && r.qualified && !r.revoked && owned(s) && !audit_slot_,
                 "modeled normal checked release did not own a healthy older record");
            r.live = r.qualified = false;
            r.captured = 0;
            ++n_.release;
        }
    }
    need(bool(d_.c0_write_fire) == bool(c0_), "unexpected modeled c0 observation");
    if (c0_) {
        const auto w = *c0_;
        auto& r = slot_[w.slot];
        need(owned(w.slot) && r.captured == w.half && !(d_.fill_source_prepared & bit(w.slot))
             && d_.bulk_aw_active && d_.bulk_aw_window == bit(w.slot) && d_.c0_write_op == 1
             && d_.c0_write_beat == beat_addr(w.slot, w.half) && d_.c0_write_strobe == Full
             && peek(d_.c0_write_data) == w.data,
             "old upload observation lost correct order/full-beat/strobe/window/payload");
        r.captured |= bit(w.half);
        r.data[w.half] = w.data;
        c0_.reset();
        ++n_.writes;
    }
}

void Bench::sample() {
    check(live_mask(), qualified_mask(), revoked_mask());
    observe_revoke();
    observe_audit();
    observe_lender();
}

void Bench::check(unsigned live, unsigned qualified, unsigned revoked) {
    need(d_.revoke_record_live == live && d_.revoke_record_epoch == epochs()
         && d_.qualified_source == qualified && d_.qualified_epoch == epochs(true)
         && d_.revoked_source == revoked && !d_.audit_common_fault && !d_.audit_slot_parked
         && !d_.audit_slot_transport_fault && !d_.revoke_integrity_fault,
         "lower changed original raw record/qualification identity, peer, or emitted unexpected fault");
}

void Bench::arm(unsigned s) {
    need(!slot_[s].live && !d_.fill_arm_fire && state_ == Stage::Idle,
         "test attempted to arm a nonempty record or wrong execution phase");
    d_.fill_arm_epoch = insert(d_.fill_arm_epoch, s, Epochs[s]);
    d_.fill_arm_fire = bit(s);
    tick();
    d_.fill_arm_fire = 0;
    eval();
    need(slot_[s].live && slot_[s].epoch == Epochs[s] && owned(s),
         "genuine observed original arm did not create its exact parallel identity");
    check(live_mask(), qualified_mask(), revoked_mask());
}

void Bench::upload(unsigned s) {
    need(owned(s) && !slot_[s].captured && !c0_, "test failed to book an empty original upload");
    for (unsigned h = 0; h < 2; ++h) {
        const auto data = pattern(s, h);
        c0_ = Upload{s, h, data};
        d_.bulk_aw_active = 1;
        d_.bulk_aw_window = bit(s);
        d_.c0_write_op = 1;
        d_.c0_write_beat = beat_addr(s, h);
        d_.c0_write_strobe = Full;
        drive(d_.c0_write_data, data);
        d_.c0_write_fire = 1;
        tick();
        d_.c0_write_fire = 0;
        eval();
        need(!c0_ && slot_[s].captured == (bit(h + 1) - 1), "missing actual ordered final c0 observation");
    }
    d_.bulk_aw_active = d_.bulk_aw_window = 0;
    // Explicit already paid stand-in for the old lender's two WRITE results,
    // exact original accepted B, and still-live same-epoch authority.
    d_.fill_source_write_paid_mask |= Both << (2 * s);
    d_.fill_source_prepared |= bit(s);
    d_.fill_source_b_paid |= bit(s);
    eval();
}

void Bench::begin_audit(unsigned s) {
    need(state_ == Stage::Idle && !audit_offer_ && !d_.audit_cmd_valid && available(s),
         "fixture did not start an independently prepared original resident audit");
    audit_offer_ = s;
    d_.audit_cmd_slot = s;
    d_.audit_cmd_source_epoch = Epochs[s];
    d_.audit_cmd_valid = 1;
    tick();
    d_.audit_cmd_valid = 0;
    eval();
    need(!audit_offer_ && audit_slot_ == s && state_ == Stage::Offer && !slot_[s].qualified,
         "genuine new audit command did not book only its own fresh READ");
}

void Bench::guard_half() {
    need(state_ == Stage::Offer && d_.guard_req_valid && !d_.guard_req_ready && !issued_,
         "fixture did not hold a real new original READ before physical acceptance");
    for (unsigned i = 0; i < Short; ++i)
        tick();
    d_.guard_req_ready = 1;
    tick();
    d_.guard_req_ready = 0;
    eval();
    need(state_ == Stage::Wait && issued_ && !d_.guard_req_valid && d_.audit_guard_owed,
         "genuine prior guard READ did not issue separately");
    for (unsigned i = 0; i < Hold; ++i)
        tick();
    lower_ = slot_[*audit_slot_].data[half_];
    d_.guard_rsp_tag = issued_->tag;
    drive(d_.guard_rsp_data, *lower_);
    d_.guard_rsp_valid = 1;
    tick();
    d_.guard_rsp_valid = 0;
    eval();
    need(!lower_ && !issued_ && !d_.audit_guard_owed, "actual distinct original guard terminal failed to pay");
}

void Bench::traverse_audit() {
    guard_half();
    need(state_ == Stage::Between && !d_.guard_req_valid && !d_.audit_rsp_valid,
         "real lower payment did not retain separate between phase");
    tick();
    guard_half();
    need(state_ == Stage::Report && d_.audit_rsp_valid && !d_.audit_rsp_ready,
         "fully compared authentic original audit never produced a held report");
    for (unsigned i = 0; i < Hold; ++i)
        tick();
}

void Bench::pay_report() {
    need(audit_slot_ && state_ == Stage::Report && d_.audit_rsp_valid && !d_.audit_rsp_ready
         && !slot_[*audit_slot_].qualified,
         "fixture tried to pay absent or prequalified original good report");
    const unsigned s = *audit_slot_;
    d_.audit_rsp_ready = 1;
    tick();
    d_.audit_rsp_ready = 0;
    eval();
    need(!audit_slot_ && state_ == Stage::Idle && !d_.audit_rsp_valid && slot_[s].qualified,
         "genuine paid report did not authorize exactly its original record");
    check(live_mask(), qualified_mask(), revoked_mask());
}

void Bench::gates(bool live, bool hard) {
    d_.revoke_scope_live = live;
    d_.revoke_hard_fault = hard;
    eval();
}

void Bench::preview(Revoke r, bool ready) {
    need(!revoke_valid_ && !d_.revoke_valid, "fixture would replace a still-offered revoke");
    revoke_head_ = r;
    put_revoke(r);
    eval();
    need(bool(d_.revoke_ready) == ready && !d_.revoke_taken, "prospective revoke qualification did not match expected gate");
}

void Bench::present(Revoke r) {
    need(!revoke_valid_ && !d_.revoke_valid && !ack_valid_ && !verifying_, "fixture offered a second unresolved revoke");
    revoke_head_ = r;
    put_revoke(r);
    revoke_valid_ = true;
    d_.revoke_valid = 1;
    eval();
}

void Bench::hold_revoke(unsigned n) {
    need(revoke_valid_ && d_.revoke_valid && !d_.revoke_ready && !d_.revoke_taken,
         "fixture did not keep a genuine refused or not-yet-qualified original revoke visible");
    for (unsigned i = 0; i < n; ++i)
        tick();
}

void Bench::take_revoke() {
    need(revoke_valid_ && d_.revoke_valid && d_.revoke_ready && d_.revoke_taken && !d_.revoke_ack_valid,
         "old exact live revoke was not free to pay at the distinct target edge");
    tick();
    revoke_valid_ = false;
    d_.revoke_valid = 0;
    eval();
    check(Both, bit(A), bit(B));
    need(verifying_ && !d_.revoke_ack_valid && !d_.revoke_ready,
         "actual qualification changed without required separate post-edge verification");
    gates(false, true);
    tick();
    need(!verifying_ && ack_valid_ && d_.revoke_ack_valid && !d_.revoke_ready,
         "verified selected state-only revocation did not actually publish its delayed ACK");
}

void Bench::hold_ack(unsigned n) {
    need(ack_valid_ && d_.revoke_ack_valid && !d_.revoke_ack_ready, "fixture cannot hold an absent distinct ACK");
    for (unsigned i = 0; i < n; ++i)
        tick();
}

void Bench::take_ack() {
    need(ack_valid_ && d_.revoke_ack_valid && !d_.revoke_ack_ready, "fixture cannot pay an absent distinct ACK");
    d_.revoke_ack_ready = 1;
    tick();
    d_.revoke_ack_ready = 0;
    eval();
    need(!ack_valid_ && !d_.revoke_ack_valid, "exact old revocation ACK did not retire");
}

void Bench::reject_reaudit() {
    // Isolation-only discrimination: remove only the BFM quarantine
    // predicate, leaving paid proof, old record and live source untouched.
    // This is not an allowed recovery action in the mounted implementation.
    quarantine(0);
    need(!available(B) && slot_[B].revoked && !slot_[B].qualified,
         "revoked scope was not independently fastened before testing original audit");
    audit_offer_ = B;
    d_.audit_cmd_slot = B;
    d_.audit_cmd_source_epoch = Epochs[B];
    d_.audit_cmd_valid = 1;
    for (unsigned i = 0; i < Hold; ++i)
        tick();
}

void Bench::release(unsigned s) {
    need(state_ == Stage::Idle && !audit_offer_ && owned(s) && slot_[s].qualified && !slot_[s].revoked,
         "test modeled checked healthy release without the exact prior paid original qualification");
    d_.fill_checked_release_fire = bit(s);
    tick();
    d_.fill_checked_release_fire = 0;
    eval();
    need(!slot_[s].live && !slot_[s].qualified && slot_[s].epoch == Epochs[s],
         "old ordinary checked release no longer preserved historical generation");
    check(live_mask(), qualified_mask(), revoked_mask());
}

void Bench::finish(Mode mode) {
    const bool good = mode == Mode::Directed, healthy = mode == Mode::Healthy;
    const bool peer_release = mode == Mode::PeerRelease, wrong = !good && !healthy && !peer_release;
    const bool ordinary_release = healthy || peer_release;
    const unsigned live = ordinary_release ? bit(B) : Both;
    const unsigned qualified = good ? bit(A) : (ordinary_release ? bit(B) : Both);
    eval();
    check(live, qualified, good ? bit(B) : 0);
    need(state_ == Stage::Idle && !audit_slot_ && !issued_ && !lower_ && !d_.audit_rsp_valid
         && !d_.guard_req_valid && !d_.revoke_ack_valid && !d_.revoke_ready
         && bool(d_.revoke_valid) == (wrong || peer_release) && bool(d_.audit_cmd_valid) == good
         && d_.fill_lease_active == live && d_.fill_lease_epoch == (ordinary_release
                                                                  ? insert(0, B, Epochs[B]) : epochs()),
         "actual qualified source/revoke and original independent lender ledgers did not settle");
    need(n_.armed == 2 && n_.writes == 4 && n_.commands == 2 && n_.guard == 4 && n_.returned == 4
         && n_.report == 2 && n_.guard_hold == 4 * Short && n_.debt_hold == 4 * Hold
         && n_.report_hold == 2 * Hold && n_.release == unsigned(ordinary_release)
         && n_.peer_arm == unsigned(good) && n_.peer_release == unsigned(peer_release)
         && n_.raw_audit == unsigned(good) && (good ? n_.blocked_active >= 2 * Hold : n_.blocked_active == 0)
         && n_.scope_low == ((good || peer_release) ? Hold : 0u) && n_.hard_hold == (good ? Hold : 0u)
         && n_.bad_hold == (wrong ? Hold : 0u) && n_.reaudit_block == (good ? Hold : 0u)
         && n_.revoke == unsigned(good) && n_.verify == n_.revoke && n_.ack == n_.verify
         && n_.ack_hold == (good ? Hold : 0u),
         "independent observed original upload/audit/guard/revoke/ACK cut counts diverged");

    const char* tag = good ? "directed" : healthy ? "healthy" : peer_release ? "peer_release"
        : mode == Mode::WrongPeer ? "wrong_peer" : mode == Mode::WrongEpoch ? "wrong_epoch"
        : mode == Mode::WrongGroup ? "wrong_group" : "wide_range";
    std::cout << "PASS dxa_resident_upload_failed_revoke_" << tag
              << " checks=" << n_.checks << " cycles=" << n_.cycles << " arms=" << n_.armed
              << " c0_writes=" << n_.writes << " audit_commands=" << n_.commands
              << " guard_reads=" << n_.guard << " guard_returns=" << n_.returned << " report_paid=" << n_.report
              << " guard_held=" << n_.guard_hold << " guard_debt=" << n_.debt_hold << " report_held=" << n_.report_hold
              << " ordinary_release=" << n_.release << " peer_arm_block=" << n_.peer_arm
              << " peer_release_block=" << n_.peer_release << " fresh_audit_block=" << n_.raw_audit
              << " active_audit_block=" << n_.blocked_active << " scope_withheld=" << n_.scope_low
              << " hard_gate=" << n_.hard_hold << " bad_record_held=" << n_.bad_hold
              << " revoke_taken=" << n_.revoke << " verify_edge=" << n_.verify
              << " ack_held=" << n_.ack_hold << " ack_paid=" << n_.ack
              << " revoked_reaudit_held=" << n_.reaudit_block << " final_live=" << live
              << " final_qualified=" << qualified << " final_revoked=" << revoked_mask() << '\n';
    d_.final();
}

void qualify(Bench& b, unsigned slot) {
    b.arm(slot);
    b.upload(slot);
    b.audit(slot);
}

void exercise(Bench& b, Mode mode) {
    b.label("real_B_audit_from_exact_original_c0_and_paid_report");
    qualify(b, B);
    b.check(bit(B), bit(B), 0);

    if (mode == Mode::Directed) {
        b.label("fresh_peer_A_arm_and_exact_B_revoke_cannot_share_edge");
        b.quarantine(bit(B));
        b.gates(true);
        b.preview(selected(B), true);
        b.present(selected(B));
        b.arm(A);
        b.check(Both, bit(B), 0);

        b.label("fresh_A_audit_and_original_A_read_report_debt_block_B_revoke");
        b.gates(false);
        b.upload(A);
        b.gates(true);
        b.begin_audit(A);
        b.traverse_audit();
        b.gates(false);
        b.pay_report();
        b.check(Both, Both, 0);
        b.label("live_and_hard_safety_reject_when_no_ordinary_debt_remaining");
        b.hold_revoke(Hold);
        b.gates(true, true);
        b.hold_revoke(Hold);
        b.gates(true);

        b.label("one_actual_B_only_qualification_clear_then_separate_checked_ACK");
        b.take_revoke();
        b.hold_ack(Hold);
        b.take_ack();
        b.check(Both, bit(A), bit(B));
        b.label("old_B_cannot_repeat_original_audit_even_without_isolation_BFM_quarantine");
        b.reject_reaudit();
    } else {
        b.label("independently_accepted_original_A_audit_before_discrimination");
        qualify(b, A);
        b.check(Both, Both, 0);
        b.gates(true);
        if (mode == Mode::Healthy) {
            b.label("ordinary_healthy_release_of_A_does_not_own_failed_revoke");
            b.preview(selected(B), false);
            b.release(A);
            b.check(bit(B), bit(B), 0);
        } else if (mode == Mode::PeerRelease) {
            b.label("otherwise_eligible_exact_B_revoke_cannot_share_actual_peer_A_release");
            b.quarantine(bit(B));
            b.preview(selected(B), true);
            b.present(selected(B));
            b.release(A);
            b.check(bit(B), bit(B), 0);
            b.gates(false);
            b.hold_revoke(Hold);
        } else {
            b.label("one_exactly_wrong_revoke_axis_held_without_state_or_receipt");
            // Wrong-peer isolation only: both modeled lenders have quarantine
            // high, so the peer is denied by exact selected scope, not healthy status.
            b.quarantine(mode == Mode::WrongPeer ? Both : bit(B));
            b.preview(selected(B), true);
            auto r = selected(B);
            if (mode == Mode::WrongPeer)
                r = selected(A);
            else if (mode == Mode::WrongEpoch)
                r.source ^= 0x01000000u;
            else if (mode == Mode::WrongGroup)
                r.group ^= 0x01000000u;
            else
                r.end += 64;
            b.present(r);
            b.hold_revoke(Hold);
            b.check(Both, Both, 0);
        }
    }
    b.finish(mode);
}
} // namespace

int main(int argc, char** argv) {
    try {
        Mode mode = Mode::Directed;
        const std::string_view arg = argc == 2 ? argv[1] : "";
        if (argc == 2 && arg == "--healthy")
            mode = Mode::Healthy;
        else if (argc == 2 && arg == "--peer-release")
            mode = Mode::PeerRelease;
        else if (argc == 2 && arg == "--wrong-peer")
            mode = Mode::WrongPeer;
        else if (argc == 2 && arg == "--wrong-epoch")
            mode = Mode::WrongEpoch;
        else if (argc == 2 && arg == "--wrong-group")
            mode = Mode::WrongGroup;
        else if (argc == 2 && arg == "--wide-range")
            mode = Mode::WideRange;
        else if (argc != 1)
            throw std::runtime_error("usage: tb_dxa_resident_upload_failed_revoke [--healthy|--peer-release|--wrong-peer|--wrong-epoch|--wrong-group|--wide-range]");
        Bench b;
        exercise(b, mode);
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "FAIL dxa_resident_upload_failed_revoke " << e.what() << '\n';
        return 1;
    }
}

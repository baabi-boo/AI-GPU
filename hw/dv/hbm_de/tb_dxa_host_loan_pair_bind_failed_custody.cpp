// SPDX-License-Identifier: Apache-2.0
//
// P126 isolated binder boundary regression. Public pins model the selector,
// lender, stock tile and P126 coordinator; no mounted or physical claim.
#include "VVX_dxa_host_loan_pair_bind_failed_custody.h"

#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <string_view>

namespace {

constexpr unsigned count_width = 19; // Matches this actual generated header.
constexpr unsigned expected_bytes = 72;
constexpr unsigned selected_mask = 5;
constexpr unsigned transfer_kind = 3;
constexpr unsigned transfer_status = 3;

constexpr std::uint64_t packed(std::uint32_t lo, std::uint32_t hi) {
    return (std::uint64_t{hi}<<32)|lo;
}
constexpr std::uint64_t aggregate(unsigned role0,unsigned role2) {
    return (std::uint64_t{role2}<<(2*count_width))|role0;
}

struct Key {
    unsigned slot;
    std::uint32_t source, group, base, end;
    std::uint64_t seq;
    bool operator==(const Key& x) const {
        return slot==x.slot && source==x.source && group==x.group && base==x.base && end==x.end && seq==x.seq;
    }
};

constexpr Key a{0,0x8117ca2fu,0x8aded013u,0x00003000u,0x00003080u,packed(0x098e4ad1u,0xd7cf816au)};
constexpr Key b{1,0xd057ca2fu,0xe34cd063u,0x7fffff80u,0x80000000u,packed(0xae8e4ad1u,0x11af816au)};

Key different(Key k,unsigned field) {
    switch (field) {
    case 0: k.slot^=1u; break;
    case 1: k.source^=0x80000000u; break;
    case 2: k.group^=0x80000000u; break;
    case 3: k.base^=0x80u; break;
    case 4: k.end^=0x80u; break;
    case 5: k.seq^=0x80000000ull; break;
    default: k.seq^=0x8000000000000000ull; break;
    }
    return k;
}

struct Ack {
    Key key;
    bool before, after;
    unsigned status;
    bool operator==(const Ack& x) const {
        return key==x.key && before==x.before && after==x.after && status==x.status;
    }
};

struct Totals {
    unsigned checks=0, cycles=0, cases=0, joint=0, tile_pays=0, owned_failures=0,
             apply_pulses=0, takes=0, acks=0, retire=0, loan_release=0, fill_release=0,
             bind_held=0, tile_held=0, release_held=0, ack_held=0;
    void tally(const Totals& x) {
        checks+=x.checks; cycles+=x.cycles; cases+=x.cases; joint+=x.joint;
        tile_pays+=x.tile_pays; owned_failures+=x.owned_failures;
        apply_pulses+=x.apply_pulses; takes+=x.takes; acks+=x.acks;
        retire+=x.retire; loan_release+=x.loan_release; fill_release+=x.fill_release;
        bind_held+=x.bind_held; tile_held+=x.tile_held; release_held+=x.release_held; ack_held+=x.ack_held;
    }
};
struct Edge { bool bind, failure, take, ack, release; };

VerilatedContext* setup(VerilatedContext& c) {
    c.threads(1);
    c.assertOn(true);
    return &c;
}

class Bench {
    VerilatedContext ctx_;
    bool held_bind_=false, held_fill_=false, held_tile_=false, held_loan_=false,
         held_release_=false, held_ack_=false;
    Key held_bind_key_{};
    std::uint64_t held_loan_key_=0;
    std::uint32_t held_loan_end_=0, held_fill_epoch_=0, held_tile_epoch_=0, held_release_epoch_=0;
    unsigned held_bind_job_=0, held_bind_expected_=0, held_tile_job_=0;
    bool held_bind_context_=false;
    Ack held_record_{};
    unsigned joint_cycle_=0, failure_cycle_=0, apply_cycle_=0;

public:
    VVX_dxa_host_loan_pair_bind_failed_custody d{setup(ctx_)};
    Totals n;
    const Key original;
    const std::string_view label;

    Bench(Key k,std::string_view why) : original(k), label(why) {
        n.cases=1;
        d.clk=0; d.reset=1;
        d.bind_valid=0; d.bind_context_ok=0; drive_selector({});
        d.bind_expected_bytes=0; d.bind_job=0;
        d.fill_bind_ready=0; d.fill_source_prepared=0; d.fill_lease_active=0;
        d.fill_lease_epoch=0; d.fill_quarantined=0; d.fill_release_fire=0;
        d.loan_valid=0; d.loan_epoch=0; d.loan_source_base=0; d.loan_source_end=0; d.loan_release_ready=0;
        d.tile_bind_ready=0; d.tile_lease_active=0; d.tile_lease_epoch=0; d.tile_lease_seq=0;
        d.tile_fault=0; d.tile_program_acked=0; d.tile_owner_drained=0; d.tile_lane_sealed=0;
        d.tile_group_retire_fire=0; d.tile_rsp_fire=0;
        clear_receipt();
        d.custody_scope_live=0; d.custody_route_mask=0; d.custody_expected_quarantine=0;
        d.custody_lender_failed_held=0; d.custody_hard_fault=0; d.custody_apply=0;
        d.custody_permit=0; drive_command({}); d.custody_ack_ready=0;
        tick(); tick();
        d.reset=0; drive_selector(original); drive_command(original);
        settle();
        need(!d.adapter_active && !d.adapter_transport_fault && !d.adapter_quarantined
             && !d.custody_integrity_fault && !d.custody_ready && !d.custody_ack_valid && !d.custody_owned_failed_receipt,"owner did not start cold");
    }

    ~Bench() { d.final(); }

    void need(bool yes,std::string_view why) {
        ++n.checks;
        if (!yes) throw std::runtime_error(std::string(label)+" cycle "+std::to_string(n.cycles)+": "+std::string(why));
    }

    void settle() {
        // The modeled lender accepts its exact old bind on the joint edge,
        // not before the real output loan_ready from the attached binder.
        // loan_ready itself cannot depend on this modeled fill_bind_ready.
        d.fill_bind_ready=0;
        d.eval();
        d.fill_bind_ready=d.fill_bind_valid && d.loan_valid && d.loan_ready;
        d.eval();
    }

    void drive_selector(const Key& k) {
        d.selected_slot=k.slot; d.bind_source_epoch=k.source; d.bind_epoch=k.group;
        d.bind_source_base=k.base; d.bind_source_end=k.end; d.bind_seq=k.seq;
    }

    void drive_command(const Key& k) {
        d.custody_slot=k.slot; d.custody_source_epoch=k.source; d.custody_group_epoch=k.group;
        d.custody_source_base=k.base; d.custody_source_end=k.end; d.custody_member_seq=k.seq;
    }

    void drive_loan(const Key& k) {
        d.loan_epoch=k.source; d.loan_source_base=k.base; d.loan_source_end=k.end;
    }

    void clear_receipt() {
        d.tile_rsp_epoch=0; d.tile_rsp_success=0; d.tile_rsp_member_seq=0; d.tile_rsp_member_kind=0;
        d.tile_rsp_member_status=0; d.tile_rsp_member_bytes=0; d.tile_rsp_member_projected=0;
        d.tile_rsp_raw_tag=0; d.tile_rsp_raw_publish_status=0; d.tile_rsp_raw_publish_committed_bytes=0;
        d.tile_rsp_raw_fetch_valid=0; d.tile_rsp_raw_fetch_status=0; d.tile_rsp_raw_fetch_meta_beats=0;
        d.tile_rsp_raw_child_valid=0; d.tile_rsp_raw_agg_cta_mask=0; d.tile_rsp_raw_agg_notified_mask=0;
        d.tile_rsp_raw_agg_outcome=0; d.tile_rsp_raw_agg_status=0; d.tile_rsp_raw_agg_codec_status=0;
        d.tile_rsp_raw_agg_bytes=0; d.tile_rsp_raw_lease_protocol_fault=0;
    }

    void drive_receipt(bool healthy) {
        clear_receipt();
        d.tile_rsp_success=healthy;
        d.tile_rsp_epoch=original.group; d.tile_rsp_member_seq=original.seq; d.tile_rsp_raw_tag=original.group;
        d.tile_rsp_member_projected=3;
        d.tile_rsp_member_kind=healthy?0:(transfer_kind|(transfer_kind<<3));
        d.tile_rsp_member_status=healthy?0:(transfer_status|(transfer_status<<8));
        const unsigned lo=healthy?expected_bytes:32, hi=healthy?expected_bytes:24;
        d.tile_rsp_member_bytes=packed(lo,hi);
        d.tile_rsp_raw_publish_committed_bytes=128;
        d.tile_rsp_raw_fetch_valid=1; d.tile_rsp_raw_fetch_meta_beats=2; d.tile_rsp_raw_child_valid=1;
        d.tile_rsp_raw_agg_cta_mask=selected_mask; d.tile_rsp_raw_agg_notified_mask=selected_mask;
        d.tile_rsp_raw_agg_outcome=healthy?0:2; d.tile_rsp_raw_agg_status=healthy?0:transfer_status;
        d.tile_rsp_raw_agg_bytes=aggregate(lo,hi);
    }

    Key selector() const {
        return {d.selected_slot,d.bind_source_epoch,d.bind_epoch,d.bind_source_base,d.bind_source_end,d.bind_seq};
    }
    Key admin() const {
        return {d.custody_slot,d.custody_source_epoch,d.custody_group_epoch,d.custody_source_base,
                d.custody_source_end,d.custody_member_seq};
    }
    Ack result() const {
        return {{d.custody_ack_slot,d.custody_ack_source_epoch,d.custody_ack_group_epoch,
                 d.custody_ack_source_base,d.custody_ack_source_end,d.custody_ack_member_seq},
                bool(d.custody_ack_before_parked),bool(d.custody_ack_after_failed_held),d.custody_ack_status};
    }

    bool raw_lease_exact() const {
        return d.fill_lease_active && d.fill_lease_epoch==original.source && d.tile_lease_active
               && d.tile_lease_epoch==original.group && d.tile_lease_seq==original.seq;
    }

    Edge tick() {
        settle();
        const Edge e{bool(d.bind_valid && d.bind_ready),bool(d.tile_rsp_fire && !d.tile_rsp_success),
                     bool(d.custody_take),bool(d.custody_ack_valid && d.custody_ack_ready),
                     bool(d.loan_release_valid && d.loan_release_ready)};
        if (!d.reset) {
            need(d.fill_bind_ready==bool(d.fill_bind_valid && d.loan_valid && d.loan_ready),
                 "modeled lender readiness did not follow the settled joint edge");
            need(e.bind==bool(d.fill_bind_valid && d.fill_bind_ready) && e.bind==bool(d.loan_valid && d.loan_ready)
                 && e.bind==bool(d.tile_bind_valid && d.tile_bind_ready),"actual three-party joint edges diverged");
            need(!held_bind_ || (d.bind_valid && selector()==held_bind_key_ && d.bind_job==held_bind_job_
                 && d.bind_expected_bytes==held_bind_expected_ && bool(d.bind_context_ok)==held_bind_context_),
                 "driver replaced a held selector offer");
            need(!held_fill_ || (d.fill_bind_valid && d.fill_bind_epoch==held_fill_epoch_),"held lender bind changed");
            need(!held_tile_ || (d.tile_bind_valid && d.tile_bind_epoch==held_tile_epoch_
                 && d.tile_bind_job==held_tile_job_),"held stock bind changed");
            need(!held_loan_ || (d.loan_valid && packed(d.loan_epoch,d.loan_source_base)==held_loan_key_
                 && d.loan_source_end==held_loan_end_),"driver replaced an already offered lender loan");
            need(!held_release_ || (d.loan_release_valid && d.loan_release_epoch==held_release_epoch_),
                 "old held ordinary release changed");
            need(!held_ack_ || (d.custody_ack_valid && result()==held_record_),"already offered custody ACK changed");
            if (e.bind) {
                need(n.joint==0 && selector()==original && d.fill_bind_epoch==original.source
                     && d.tile_bind_epoch==original.group && d.tile_bind_job==1 && d.loan_epoch==original.source
                     && d.loan_source_base==original.base && d.loan_source_end==original.end
                     && d.fill_source_prepared && d.fill_lease_active && !d.tile_lease_active
                     && !e.take && !e.ack && !d.tile_rsp_fire,"wrong tuple on true original stock/lender acceptance");
                joint_cycle_=n.cycles;
            }
            if (d.tile_rsp_fire) {
                need(n.joint==1 && n.cycles>joint_cycle_ && n.tile_pays==0 && !e.bind && !e.ack,
                     "driver did not produce a separate older accepted group result");
                if (e.failure && d.tile_lease_active && d.tile_lease_epoch==original.group
                    && d.tile_lease_seq==original.seq && d.tile_rsp_epoch==original.group
                    && d.tile_rsp_member_seq==original.seq && d.tile_rsp_raw_tag==original.group) {
                    ++n.owned_failures;
                    failure_cycle_=n.cycles;
                }
            }
            need(e.take==bool(d.custody_apply && d.custody_permit && d.custody_ready),
                 "custody take is not a jointly qualified synchronous pulse");
            if (e.take) {
                need(n.owned_failures==1 && n.cycles>failure_cycle_ && n.takes==0 && raw_lease_exact()
                     && d.custody_scope_live && d.custody_lender_failed_held && !d.fill_source_prepared
                     && d.fill_quarantined && d.custody_parked && d.custody_owned_failed_receipt
                     && !d.custody_hard_fault && !d.custody_integrity_fault && !d.adapter_protocol_fault
                     && selector()==original && admin()==original && !e.bind && !e.ack && !e.release
                     && !d.tile_rsp_fire && !d.tile_group_retire_fire && !d.fill_release_fire,
                     "custody application did not own the original paid failed group/lender");
                apply_cycle_=n.cycles;
            }
            if (d.custody_ack_valid) {
                need(n.takes==1 && n.acks==0 && n.cycles>apply_cycle_+1u
                     && d.custody_failed_held && !d.custody_parked && result()==Ack{original,true,true,0}
                     && !e.take && !e.release && !e.bind,"binder offered ACK without independently observed real state");
            }
            if (d.custody_failed_held) {
                need(n.takes==1 && d.adapter_active && d.adapter_epoch==original.group
                     && d.adapter_transport_fault && d.adapter_quarantined && !d.loan_release_valid
                     && !d.fill_bind_valid && !d.loan_ready && !d.tile_bind_valid && !d.custody_ready,
                     "failed custody dropped an old fence or offered ordinary release");
            }
            if (e.release) {
                need(n.joint==1 && n.tile_pays==1 && n.owned_failures==0 && n.retire==1
                     && n.loan_release==0 && d.loan_release_epoch==original.source
                     && d.fill_lease_active && d.fill_lease_epoch==original.source && !d.tile_lease_active
                     && !e.take && !d.custody_failed_held,
                     "healthy release was not a true old same-epoch edge after tile retirement");
            }
            n.joint+=unsigned(e.bind); n.tile_pays+=unsigned(d.tile_rsp_fire!=0);
            n.apply_pulses+=unsigned(d.custody_apply!=0); n.takes+=unsigned(e.take); n.acks+=unsigned(e.ack);
            n.retire+=unsigned(d.tile_group_retire_fire!=0); n.loan_release+=unsigned(e.release);
            n.fill_release+=unsigned(d.fill_release_fire!=0);
            held_bind_=d.bind_valid && !d.bind_ready;
            if (held_bind_) {
                held_bind_key_=selector(); held_bind_job_=d.bind_job; held_bind_expected_=d.bind_expected_bytes;
                held_bind_context_=d.bind_context_ok!=0;
            }
            held_fill_=d.fill_bind_valid && !d.fill_bind_ready;
            if (held_fill_) held_fill_epoch_=d.fill_bind_epoch;
            held_tile_=d.tile_bind_valid && !d.tile_bind_ready;
            if (held_tile_) { held_tile_epoch_=d.tile_bind_epoch; held_tile_job_=d.tile_bind_job; }
            held_loan_=d.loan_valid && !d.loan_ready;
            if (held_loan_) {
                held_loan_key_=packed(d.loan_epoch,d.loan_source_base); held_loan_end_=d.loan_source_end;
            }
            held_release_=d.loan_release_valid && !d.loan_release_ready;
            if (held_release_) held_release_epoch_=d.loan_release_epoch;
            held_ack_=d.custody_ack_valid && !d.custody_ack_ready;
            if (held_ack_) held_record_=result();
            n.bind_held+=unsigned(held_bind_); n.tile_held+=unsigned(held_tile_);
            n.release_held+=unsigned(held_release_); n.ack_held+=unsigned(held_ack_);
        }
        ctx_.timeInc(1); d.clk=1; d.eval();
        ctx_.timeInc(1); d.clk=0; settle();
        ++n.cycles;
        return e;
    }

    void quiet_custody() {
        settle();
        need(!d.custody_take && !d.custody_ack_valid,"unexpected custody application or outward ACK");
    }

    void no_ordinary() {
        settle();
        need(!d.bind_ready && !d.fill_bind_valid && !d.loan_ready && !d.tile_bind_valid && !d.loan_release_valid
             && !d.tile_group_retire_fire && !d.fill_release_fire,"old ordinary effect returned on retained fail path");
    }

    void bind(bool hold) {
        drive_selector(original);
        d.bind_valid=1; d.bind_context_ok=1; d.bind_expected_bytes=expected_bytes; d.bind_job=1;
        d.fill_lease_active=1; d.fill_lease_epoch=original.source; d.fill_source_prepared=1;
        d.tile_bind_ready=0; drive_loan(original);
        if (hold) {
            for (unsigned i=0;i<2;++i) {
                settle();
                need(d.fill_bind_valid && !d.tile_bind_valid && !d.bind_ready && !d.adapter_active,
                     "lender bind did not independently escrow before available loan");
                tick();
            }
            d.loan_valid=1;
            for (unsigned i=0;i<3;++i) {
                settle();
                need(d.tile_bind_valid && !d.bind_ready && !d.loan_ready && !d.adapter_active
                     && d.tile_bind_epoch==original.group && d.tile_bind_job==1,
                     "stock held offer moved before true joint readiness");
                tick();
            }
        } else d.loan_valid=1;
        d.tile_bind_ready=1;
        const auto edge=tick();
        need(edge.bind && !edge.take && !edge.ack && n.joint==1 && d.adapter_active
             && d.adapter_epoch==original.group && !d.custody_parked && !d.custody_owned_failed_receipt,
             "true native/lender bind did not enter original live binder");
        d.bind_valid=0; d.loan_valid=0; d.tile_bind_ready=0;
        d.tile_lease_active=1; d.tile_lease_epoch=original.group; d.tile_lease_seq=original.seq;
        d.tile_program_acked=3; d.tile_owner_drained=3; d.tile_lane_sealed=3;
        settle();
    }

    void native_pay() {
        d.tile_rsp_fire=1;
        const auto edge=tick();
        d.tile_rsp_fire=0;
        settle();
        need(!edge.bind && !edge.take && !edge.ack && n.tile_pays==1,"old stock result did not have its own real modeled edge");
    }

    void fail(bool expected_legacy_fault) {
        drive_receipt(false);
        d.tile_fault=expected_legacy_fault;
        native_pay();
        need(d.custody_parked && d.custody_owned_failed_receipt && !d.custody_failed_held
             && d.adapter_active && d.adapter_epoch==original.group && d.adapter_quarantined
             && d.adapter_transport_fault && !d.adapter_protocol_fault && !d.custody_integrity_fault,
             "old exact paid unsuccessful result did not create real owned PARKED");
        d.fill_quarantined=1;
        quiet_custody(); no_ordinary();
    }

    void retained_lender() {
        d.custody_scope_live=1; d.custody_route_mask=1u<<original.slot;
        d.custody_expected_quarantine=1u<<original.slot;
        d.custody_lender_failed_held=1; d.fill_quarantined=1; d.fill_source_prepared=0;
    }

    void enter_custody() {
        settle();
        need(d.custody_ready && !d.custody_take && !d.custody_ack_valid && d.custody_parked,
             "exact parked owner not eligible independently of apply pulse");
        d.custody_permit=1; d.custody_apply=1;
        settle();
        need(d.custody_ready && d.custody_take && !d.custody_ack_valid,
             "one permitted local apply not accepted at exact retained owner");
        const auto edge=tick();
        d.custody_apply=0;
        settle();
        need(edge.take && !edge.ack && d.custody_failed_held && !d.custody_parked && !d.custody_ack_valid
             && !d.custody_integrity_fault,"actual terminal failed state and ACK observation collapsed into one edge");
    }

    void check_ack() {
        settle();
        need(d.custody_ack_valid && result()==Ack{original,true,true,0} && d.custody_failed_held,
             "not the real exact registered failed-custody receipt");
    }
};

void consume_ack(Bench& h) {
    h.check_ack();
    h.d.custody_ack_ready=1;
    const auto done=h.tick();
    h.d.custody_ack_ready=0;
    h.quiet_custody(); h.no_ordinary();
    h.need(done.ack && !done.take && !done.release && h.n.acks==1 && h.d.custody_failed_held,
           "ACK retirement unlocked old custody or paid more than one receipt");
}

void positive(Totals& t,Key key,bool hold,bool expected_legacy_fault,std::string_view label) {
    Bench h(key,label);
    h.bind(hold);
    h.fail(expected_legacy_fault);
    h.d.custody_scope_live=1; h.d.custody_route_mask=1u<<key.slot;
    h.d.custody_expected_quarantine=1u<<key.slot;
    h.drive_command(key);
    h.d.custody_permit=1;
    for (unsigned i=0;i<3;++i) {
        h.quiet_custody(); h.no_ordinary();
        h.need(!h.d.custody_ready && h.d.custody_parked,"pre-P125 lender shape allowed new custody");
        h.tick();
    }
    h.retained_lender();
    h.d.custody_permit=0;
    for (unsigned i=0;i<3;++i) {
        h.quiet_custody(); h.no_ordinary();
        h.need(h.d.custody_ready && h.d.custody_parked && h.n.takes==0,
               "expected retained logical tile quarantine or missing permit incorrectly changed local readiness");
        h.tick();
    }
    h.enter_custody();
    // The accepted content must come from the old joint, not the current
    // administration payload; only the raw retained selector still agrees.
    h.drive_command(different(key,6));
    h.tick();
    for (unsigned i=0;i<5;++i) {
        h.check_ack(); h.no_ordinary();
        h.need(h.raw_lease_exact() && h.d.custody_owned_failed_receipt && !h.d.custody_integrity_fault,
               "failed binder changed its old ownership under sink hold");
        h.tick();
    }
    consume_ack(h);
    h.drive_command(key);
    h.d.bind_valid=1; // A fresh stock offer must never resurrect this route.
    h.d.tile_bind_ready=1;
    for (unsigned i=0;i<4;++i) {
        h.quiet_custody(); h.no_ordinary(); h.tick();
        h.need(!h.d.custody_ready && h.n.takes==1 && h.n.acks==1 && h.d.custody_failed_held,
               "one-shot consumed cut replayed or binder rearmed");
    }
    t.tally(h.n);
}

void expected_quarantine(Totals& t) {
    Bench h(b,"live merged tile-fault is expected historical quarantine");
    h.bind(true); h.fail(false); h.retained_lender();
    h.settle();
    h.need(h.d.custody_ready && !h.d.custody_take && !h.d.tile_fault && !h.d.custody_hard_fault
           && h.d.adapter_transport_fault && h.d.adapter_quarantined,
           "otherwise exact parked baseline never qualified");
    h.tick();
    // Change only the inherited merged tile bit; detailed hard safety and
    // every source/role/old lease remain exact.
    h.d.tile_fault=1;
    h.quiet_custody();
    h.need(h.d.custody_ready && h.d.adapter_transport_fault && h.d.adapter_quarantined,
           "expected legacy tile quarantine incorrectly vetoed the new custody cut");
    h.enter_custody();
    h.tick();
    h.check_ack(); h.tick();
    consume_ack(h);
    t.tally(h.n);
}

void failure_provenance(Totals& t) {
    for (unsigned k=0;k<6;++k) {
        Bench h(b,k==5?"true old successful receipt followed by late generic park":
                         "foreign paid stock result is not owned unsuccessful receipt");
        h.bind(k%2!=0);
        h.drive_receipt(k==5);
        switch (k) {
        case 0: h.d.tile_rsp_epoch^=0x80000000u; break;
        case 1: h.d.tile_rsp_raw_tag^=0x80000000u; break;
        case 2: h.d.tile_rsp_member_seq^=0x80000000ull; break;
        case 3: h.d.tile_rsp_member_seq^=0x8000000000000000ull; break;
        case 4: h.d.tile_lease_seq^=0x8000000000000000ull; break;
        default: h.d.tile_fault=1; break;
        }
        h.native_pay();
        h.d.tile_lease_seq=b.seq; h.d.tile_fault=0;
        h.retained_lender();
        h.d.custody_permit=1;
        for (unsigned i=0;i<3;++i) {
            h.quiet_custody(); h.no_ordinary();
            h.need(h.d.custody_parked && !h.d.custody_ready && !h.d.custody_owned_failed_receipt
                   && h.d.adapter_active && h.d.adapter_quarantined && h.n.owned_failures==0
                   && (h.d.adapter_protocol_fault!=0)==(k!=5),
                   "generic PARKED or a foreign unsuccessful terminal minted real custody provenance");
            h.tick();
        }
        t.tally(h.n);
    }
    for (unsigned k=0;k<2;++k) {
        Bench h(a,k==0?"early apply while an exact failure is only words":
                         "early apply on same edge as old paid unsuccessful result");
        h.bind(false);
        h.retained_lender();
        h.drive_receipt(false);
        h.d.custody_permit=1; h.d.custody_apply=1; h.d.tile_rsp_fire=k;
        h.quiet_custody();
        h.need(!h.d.custody_ready && !h.d.custody_parked && !h.d.custody_owned_failed_receipt,
               "live/unpaid group appeared eligible at the early edge");
        const auto early=h.tick();
        h.d.custody_apply=0; h.d.tile_rsp_fire=0;
        h.need(!early.take && !early.ack && h.d.custody_integrity_fault,"early apply was not diagnosed");
        if (k==0) h.native_pay();
        h.quiet_custody(); h.no_ordinary(); h.tick();
        h.need(h.d.custody_parked && h.d.custody_owned_failed_receipt && !h.d.custody_failed_held
               && !h.d.custody_ready && h.n.takes==0 && h.n.tile_pays==1,
               "later exact old payment retrospectively validated early pulse");
        t.tally(h.n);
    }
}

void wrong_apply(Totals& t) {
    for (unsigned k=0;k<8;++k) {
        Bench h(b,k==7?"lower locally ready, but no independent administrative permit":
                         "wrong apply field names a different original scope");
        h.bind(k%2==0); h.fail(true); h.retained_lender();
        if (k<7) h.drive_command(different(b,k));
        h.d.custody_apply=1; h.d.custody_permit=k<7;
        h.quiet_custody(); h.no_ordinary();
        h.need(bool(h.d.custody_ready)==(k==7),"wrong selected identity or permit feedback in local READY");
        const auto pulse=h.tick();
        h.d.custody_apply=0; h.d.custody_permit=1; h.drive_command(b);
        h.quiet_custody(); h.no_ordinary(); h.tick();
        h.need(!pulse.take && h.d.custody_parked && h.d.custody_owned_failed_receipt && h.d.custody_integrity_fault
               && !h.d.custody_ready && !h.d.custody_failed_held && h.n.acks==0,
               "invalid pulse spent resource or qualified later matching tuple");
        t.tally(h.n);
    }
}

void current_deny(Totals& t) {
    {
        Bench h(b,"independent current hard gate without apply leaves clean wait");
        h.bind(true); h.fail(true); h.retained_lender();
        h.d.custody_hard_fault=1;
        h.quiet_custody(); h.no_ordinary();
        h.need(!h.d.custody_ready && h.d.custody_parked && !h.d.custody_integrity_fault,
               "dedicated live hard fault did not block READY independently");
        h.tick();
        h.d.custody_hard_fault=0;
        h.quiet_custody();
        h.need(h.d.custody_ready && !h.d.custody_integrity_fault,
               "no issued pulse was misclassified as an applied or sticky error");
        // Now sample an invalid pulse on the exact current-hard edge.
        h.d.custody_hard_fault=1; h.d.custody_apply=1; h.d.custody_permit=1;
        h.quiet_custody();
        h.need(!h.d.custody_ready,"current hard fault enabled same-edge acceptance");
        h.tick();
        h.d.custody_apply=0; h.d.custody_hard_fault=0;
        h.quiet_custody(); h.no_ordinary(); h.tick();
        h.need(h.d.custody_integrity_fault && h.d.custody_parked && !h.d.custody_ready
               && !h.d.custody_failed_held && h.n.takes==0,"invalid hard-edge pulse rolled ordinary park into custody");
        t.tally(h.n);
    }
    for (unsigned k=0;k<12;++k) {
        Bench h(b,"current selector/lender/stock identity fails independently of matching admin");
        h.bind(false); h.fail(true); h.retained_lender();
        switch (k) {
        case 0: h.d.custody_scope_live=0; break;
        case 1: h.d.custody_route_mask=3; break;
        case 2: h.d.custody_expected_quarantine=3; break;
        case 3: h.d.fill_lease_active=0; break;
        case 4: h.d.fill_lease_epoch^=0x80000000u; break;
        case 5: h.d.fill_quarantined=0; break;
        case 6: h.d.fill_source_prepared=1; break;
        case 7: h.d.custody_lender_failed_held=0; break;
        case 8: h.d.tile_lease_seq^=0x8000000000000000ull; break;
        case 9: h.drive_selector(different(b,0)); break;
        case 10:
            // Even two matching *current* foreign tuples cannot replace
            // the window recorded on the true original joint edge.
            h.drive_selector(different(b,3)); h.drive_command(different(b,3)); break;
        default:
            // A forbidden stale lower loan is diagnosed from actual local
            // logic in the same edge, before registered old protocol fault.
            h.drive_loan(b); h.d.loan_valid=1; break;
        }
        h.d.custody_apply=1; h.d.custody_permit=1;
        h.quiet_custody(); h.no_ordinary();
        h.need(!h.d.custody_ready && h.d.custody_parked,"live bound mismatch still accepted selected apply");
        h.tick();
        h.d.custody_apply=0; h.quiet_custody(); h.no_ordinary(); h.tick();
        h.need(h.d.custody_integrity_fault && h.d.custody_parked && !h.d.custody_failed_held
               && h.n.takes==0 && h.n.acks==0,"invalid live relation spent actual lower state");
        t.tally(h.n);
    }
}

void post_apply(Totals& t) {
    for (unsigned k=0;k<4;++k) {
        Bench h(b,k==0?"postapply current hard loss before ACK observation":
                         "postapply retained observation denied without rollback");
        h.bind(k%2!=0); h.fail(true); h.retained_lender(); h.enter_custody();
        // The apply already happened. This is one later real contextual
        // edge, before public ACK VALID was ever observable.
        switch (k) {
        case 0: h.d.custody_hard_fault=1; break;
        case 1: h.d.custody_scope_live=0; break;
        case 2: h.d.fill_lease_epoch^=0x80000000u; break;
        default: h.d.custody_apply=1; break;
        }
        h.d.custody_ack_ready=1;
        h.quiet_custody(); h.no_ordinary();
        const auto bad=h.tick();
        h.need(!bad.take && !bad.ack && h.d.custody_failed_held && !h.d.custody_parked
               && h.d.custody_integrity_fault,"postapply hazard reverted committed state or invented ACK");
        h.d.custody_hard_fault=0; h.d.custody_scope_live=1; h.d.custody_apply=0;
        h.d.fill_lease_epoch=b.source;
        for (unsigned i=0;i<5;++i) {
            h.quiet_custody(); h.no_ordinary(); h.tick();
            h.need(h.d.custody_failed_held && !h.d.custody_ready && h.raw_lease_exact()
                   && h.n.takes==1 && h.n.acks==0,"cleared condition reopened failed observation or released earlier cut");
        }
        t.tally(h.n);
    }
}

void held_ack(Totals& t) {
    Bench h(b,"already registered old ACK is immutable despite late safety loss");
    h.bind(true); h.fail(true); h.retained_lender(); h.enter_custody();
    h.tick();
    h.check_ack(); h.tick(); // Sample an actually stalled old ACK first.
    h.d.custody_hard_fault=1; h.d.custody_scope_live=0;
    h.drive_selector(a); h.drive_command(a); h.d.custody_permit=0;
    h.d.custody_apply=1;
    for (unsigned i=0;i<7;++i) {
        h.check_ack(); h.no_ordinary();
        h.need(!h.d.custody_take && !h.d.custody_ready && h.n.acks==0,
               "late independent admin or safety loss overrode existing held ACK");
        h.tick();
        h.d.custody_apply=0;
    }
    // This tests the lower sender's hold obligation only; the mounted
    // coordinator remains responsible for current checked READY.
    h.d.custody_hard_fault=0; h.d.custody_scope_live=1; h.drive_selector(b);
    consume_ack(h);
    h.need(h.d.custody_integrity_fault && h.d.custody_failed_held && h.n.takes==1 && h.n.acks==1,
           "old ACK acceptance cleared integrity, rolled back or applied twice");
    t.tally(h.n);
}

void healthy(Totals& t,bool held) {
    Bench h(a,held?"legacy successful exact release with held original bind":
                   "legacy successful exact release with fast joint bind");
    h.bind(held);
    h.drive_receipt(true); h.native_pay();
    h.quiet_custody(); h.no_ordinary();
    h.need(!h.d.custody_ready && !h.d.custody_parked && !h.d.custody_owned_failed_receipt
           && !h.d.adapter_quarantined,"positive old terminal became failed custody authority");
    for (unsigned i=0;i<3;++i) {
        h.quiet_custody(); h.no_ordinary(); h.tick();
        h.need(h.d.adapter_active && h.d.tile_lease_active && h.n.loan_release==0,
               "legacy release preceded the true old paired retirement");
    }
    h.d.tile_group_retire_fire=1; h.tick(); h.d.tile_group_retire_fire=0;
    h.d.tile_lease_active=0;
    h.quiet_custody();
    h.need(!h.d.loan_release_valid,"legacy lender release skipped tile-clear check");
    h.tick();
    for (unsigned i=0;i<5;++i) {
        h.quiet_custody();
        h.need(h.d.loan_release_valid && h.d.loan_release_epoch==a.source && h.d.adapter_active
               && h.d.adapter_epoch==a.group && h.d.fill_lease_active && !h.d.tile_lease_active,
               "held true legacy source release changed identity");
        h.tick();
    }
    h.d.loan_release_ready=1;
    const auto release=h.tick();
    h.d.loan_release_ready=0;
    h.need(release.release && h.n.loan_release==1 && h.d.adapter_active,"actual legacy loan release not accepted");
    h.no_ordinary();
    h.d.fill_release_fire=1; h.tick(); h.d.fill_release_fire=0;
    h.d.fill_lease_active=0; h.d.fill_source_prepared=0; h.d.fill_lease_epoch=0;
    h.quiet_custody();
    h.need(h.d.adapter_active,"legacy old checked release skipped clear edge");
    h.tick();
    h.quiet_custody(); h.no_ordinary();
    h.need(!h.d.adapter_active && !h.d.adapter_transport_fault && !h.d.adapter_protocol_fault
           && !h.d.custody_integrity_fault && !h.d.custody_failed_held && h.n.retire==1
           && h.n.loan_release==1 && h.n.fill_release==1 && h.n.takes==0 && h.n.acks==0,
           "successful old retirement/release was changed by failed custody");
    t.tally(h.n);
}

} // namespace

int main(int argc,char** argv) {
    try {
        if (argc<1 || argc>2) throw std::runtime_error("at most one standalone case selector");
        const std::string_view mode=argc==2?argv[1]:"";
        std::string_view label;
        Totals t;
        if (mode.empty() && argc==1) {
            label="default";
            positive(t,a,false,false,"original fast stock/lender joint bind and slot A custody");
            positive(t,b,true,true,"original held stock/lender joint bind and slot B upper low-half boundary");
        } else if (mode=="--expected-quarantine") {
            label="expected_quarantine"; expected_quarantine(t);
        } else if (mode=="--failure-provenance") {
            label="failure_provenance"; failure_provenance(t);
        } else if (mode=="--wrong-apply") {
            label="wrong_apply"; wrong_apply(t);
        } else if (mode=="--current-deny") {
            label="current_deny"; current_deny(t);
        } else if (mode=="--post-apply") {
            label="post_apply"; post_apply(t);
        } else if (mode=="--held-ack") {
            label="held_ack"; held_ack(t);
        } else if (mode=="--healthy") {
            label="healthy"; healthy(t,false); healthy(t,true);
        } else throw std::runtime_error("unknown standalone selector");
        std::cout<<"PASS dxa_host_loan_pair_bind_failed_custody_"<<label
                 <<" checks="<<t.checks<<" cycles="<<t.cycles<<" cases="<<t.cases
                 <<" joint="<<t.joint<<" tile_pays="<<t.tile_pays<<" owned_failures="<<t.owned_failures
                 <<" apply_pulses="<<t.apply_pulses<<" takes="<<t.takes<<" acks="<<t.acks
                 <<" group_retires="<<t.retire<<" loan_releases="<<t.loan_release<<" fill_releases="<<t.fill_release
                 <<" bind_held="<<t.bind_held<<" tile_held="<<t.tile_held<<" release_held="<<t.release_held
                 <<" ack_held="<<t.ack_held<<'\n';
        return 0;
    } catch (const std::exception& e) {
        std::cerr<<"FAIL dxa_host_loan_pair_bind_failed_custody: "<<e.what()<<'\n';
        return 1;
    }
}

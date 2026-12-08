// SPDX-License-Identifier: Apache-2.0
//
// P127 isolated selector boundary. The exact RTL owns its own reservation,
// selected route and custody state; predecessor/stock/lender pins are modeled.
#include "VVX_dxa_resident_source_select_failed_custody.h"

#include <cstdint>
#include <iostream>
#include <initializer_list>
#include <stdexcept>
#include <string>
#include <string_view>

namespace {

constexpr std::uint64_t pack(std::uint32_t lo,std::uint32_t hi) {
    return std::uint64_t{lo}|(std::uint64_t{hi}<<32);
}
constexpr std::uint32_t half(std::uint64_t x,unsigned slot) {
    return static_cast<std::uint32_t>(x>>(32u*slot));
}
constexpr unsigned mask(unsigned slot) { return 1u<<slot; }

struct Key {
    unsigned slot;
    std::uint32_t source, group;
    std::uint64_t seq;
    std::uint32_t base, end, meta, meta_end;
    bool operator==(const Key& x) const {
        return slot==x.slot && source==x.source && group==x.group && seq==x.seq
            && base==x.base && end==x.end && meta==x.meta && meta_end==x.meta_end;
    }
};

constexpr Key key(unsigned slot,std::uint32_t src,std::uint32_t grp,std::uint64_t seq) {
    const std::uint32_t base=slot?0x3080u:0x3000u, meta=slot?0x3200u:0x3180u;
    return {slot,src,grp,seq,base,base+128,meta,meta+128};
}
constexpr Key a=key(0,0x824a612du,0x9912130bu,pack(0x218afd32u,0x6506184cu));
constexpr Key b=key(1,0xd01a612du,0xb1d87eadu,pack(0x81c6fd32u,0xaed3184cu));
Key newer(Key old,unsigned slot) {
    return key(slot, (slot?b.source:a.source)+0x20u, old.group+0x31u,
               pack(half(old.seq,0)+17u,half(old.seq,1)+41u));
}
Key different(Key x,unsigned field) {
    switch (field) {
    case 0: x.slot^=1u; break;
    case 1: x.source^=0x80000000u; break;
    case 2: x.group^=0x80000000u; break;
    case 3: x.seq^=0x80000000ull; break;
    case 4: x.seq^=0x8000000000000000ull; break;
    case 5: x.base^=0x80u; break;
    case 6: x.end^=0x80u; break;
    case 7: x.meta^=0x80u; break;
    default: x.meta_end^=0x80u; break;
    }
    return x;
}

struct Ack {
    Key key;
    bool before, after;
    unsigned status;
    bool operator==(const Ack& x) const {
        return key==x.key && before==x.before && after==x.after && status==x.status;
    }
};
struct Edge { bool reserve,joint,clear,take,ack; };
struct Totals {
    unsigned checks=0, cycles=0, cases=0, reserves=0, joints=0, clears=0,
             release_pulses=0, exact_old_releases=0, apply_pulses=0, takes=0, acks=0,
             public_bind_held=0, route_bind_held=0, ack_held=0;
    void tally(const Totals& x) {
        checks+=x.checks; cycles+=x.cycles; cases+=x.cases; reserves+=x.reserves;
        joints+=x.joints; clears+=x.clears; release_pulses+=x.release_pulses;
        exact_old_releases+=x.exact_old_releases; apply_pulses+=x.apply_pulses;
        takes+=x.takes; acks+=x.acks; public_bind_held+=x.public_bind_held;
        route_bind_held+=x.route_bind_held; ack_held+=x.ack_held;
    }
};
VerilatedContext* setup(VerilatedContext& c) {
    c.threads(1);
    c.assertOn(true);
    return &c;
}

class Bench {
    VerilatedContext ctx_;
    bool held_public_=false, held_context_=false, held_route_=false, held_ack_=false;
    bool route_booked_=false, had_joint_=false, old_release_=false, recovered_idle_=false;
    Key held_candidate_{}, route_book_{}, held_route_tuple_{};
    Ack held_receipt_{};
    unsigned reserve_cycle_=0, joint_cycle_=0, idle_cycle_=0, apply_cycle_=0;

public:
    VVX_dxa_resident_source_select_failed_custody d{setup(ctx_)};
    Totals n;
    const std::string_view label;
    explicit Bench(std::string_view ctx) : label(ctx) {
        n.cases=1;
        d.clk=0; d.reset=1; d.media_open=0;
        d.bind_valid=0; d.bind_context_ok=0; drive_bind(a);
        d.source_prepared=0; d.source_lease_active=0; d.source_lease_epoch=0;
        d.source_quarantined=0; d.source_release_fire=0;
        d.adapter_active=0; d.adapter_transport_fault=0; d.tile_lease_active=0; d.route_bind_ready=0;
        d.route_custody_binder_failed=0; d.route_custody_binder_epoch=0;
        d.route_custody_lender_failed_held=0; d.route_custody_current_safe=0; d.route_custody_hard_fault=0;
        d.route_custody_apply=0; d.route_custody_permit=0; drive_apply(a); d.route_custody_ack_ready=0;
        tick(); tick();
        d.reset=0; d.media_open=1;
        settle();
        need(d.configuration_ok && !d.scope_valid && !d.scope_live && !d.route_mask
             && !d.protocol_fault && !d.route_custody_integrity_fault && !d.route_custody_ready,
             "initial selector was not healthy and empty");
    }
    ~Bench() { d.final(); }

    void need(bool yes,std::string_view why) {
        ++n.checks;
        if (!yes) throw std::runtime_error(std::string(label)+" cycle "+std::to_string(n.cycles)+": "+std::string(why));
    }

    void settle() { d.eval(); }
    void drive_bind(const Key& x) {
        d.bind_slot=x.slot; d.bind_source_epoch=x.source; d.bind_epoch=x.group; d.bind_seq=x.seq;
    }
    void drive_apply(const Key& x) {
        d.route_custody_slot=x.slot; d.route_custody_source_epoch=x.source; d.route_custody_group_epoch=x.group;
        d.route_custody_member_seq=x.seq; d.route_custody_source_base=x.base; d.route_custody_source_end=x.end;
        d.route_custody_metadata_base=x.meta; d.route_custody_metadata_end=x.meta_end;
    }
    void set_source(unsigned slot,std::uint32_t epoch,bool active,bool prep,bool quarantine) {
        const auto bit=mask(slot);
        const auto shift=32u*slot;
        const std::uint64_t slot_bits=0xffffffffull<<shift;
        d.source_lease_epoch=(d.source_lease_epoch&~slot_bits)|(std::uint64_t{epoch}<<shift);
        d.source_lease_active=(d.source_lease_active&~bit)|(active?bit:0);
        d.source_prepared=(d.source_prepared&~bit)|(prep?bit:0);
        d.source_quarantined=(d.source_quarantined&~bit)|(quarantine?bit:0);
    }
    void prime() {
        set_source(0,a.source,true,true,false);
        set_source(1,b.source,true,true,false);
    }
    Key candidate() const { return key(d.bind_slot,d.bind_source_epoch,d.bind_epoch,d.bind_seq); }
    Key visible() const {
        return {d.selected_slot,d.selected_source_epoch,d.selected_group_epoch,d.selected_seq,
                d.selected_source_base,d.selected_source_end,d.selected_metadata_base,d.selected_metadata_end};
    }
    Key command() const {
        return {d.route_custody_slot,d.route_custody_source_epoch,d.route_custody_group_epoch,d.route_custody_member_seq,
                d.route_custody_source_base,d.route_custody_source_end,d.route_custody_metadata_base,
                d.route_custody_metadata_end};
    }
    Ack ack() const {
        return {{d.route_custody_ack_slot,d.route_custody_ack_source_epoch,d.route_custody_ack_group_epoch,
                d.route_custody_ack_member_seq,d.route_custody_ack_source_base,d.route_custody_ack_source_end,
                d.route_custody_ack_metadata_base,d.route_custody_ack_metadata_end},
                bool(d.route_custody_ack_before_live),bool(d.route_custody_ack_after_failed_custody),d.route_custody_ack_status};
    }

    bool owner_exact() const {
        return route_booked_ && (d.source_lease_active&mask(route_book_.slot))
               && half(d.source_lease_epoch,route_book_.slot)==route_book_.source;
    }
    bool genuine_checked_release() const {
        return route_booked_ && had_joint_ && d.scope_live && !d.route_custody_failed_held && !old_release_
               && d.adapter_active && !d.tile_lease_active && owner_exact() && d.source_release_fire==mask(route_book_.slot);
    }

    Edge tick() {
        settle();
        const Edge e{bool(d.scope_reserve_fire),bool(d.route_joint_fire),bool(d.scope_clear_fire),
                     bool(d.route_custody_take),bool(d.route_custody_ack_valid && d.route_custody_ack_ready)};
        if (!d.reset) {
            need(e.joint==bool(d.route_bind_valid && d.route_bind_ready)
                 && e.joint==bool(d.bind_valid && d.bind_ready),"joint and accepted original bind diverged");
            need(!held_public_ || (d.bind_valid && candidate()==held_candidate_ && bool(d.bind_context_ok)==held_context_),
                 "driver changed an already held public offer");
            need(!held_route_ || (d.route_bind_valid && visible()==held_route_tuple_),
                 "held original route was withdrawn or its tuple changed");
            need(!held_ack_ || (d.route_custody_ack_valid && ack()==held_receipt_),"already offered custody ACK changed");
            need(!d.scope_valid || (route_booked_ && visible()==route_book_ && d.route_mask==mask(route_book_.slot)),
                 "active route did not retain saved source/metadata/slot/full group/member tuple");
            const unsigned expected_fault=d.scope_valid && owner_exact()
                && (d.adapter_transport_fault || d.protocol_fault) ? mask(route_book_.slot) : 0;
            need(d.slot_transport_fault==expected_fault,"expected selected transport was recomputed from peer/candidate");
            need(e.take==bool(d.route_custody_apply && d.route_custody_permit && d.route_custody_ready),
                 "custody did not transfer only on qualified synchronous pulse");
            if (e.reserve) {
                need(!route_booked_ && !d.scope_valid && !d.scope_live && !d.route_bind_valid && d.bind_valid
                     && d.bind_context_ok && d.media_open && !e.joint && !e.take && !e.clear,
                     "ordinary reservation itself bought a native bind");
            }
            if (e.joint) {
                need(route_booked_ && !had_joint_ && n.cycles>reserve_cycle_ && !d.scope_live
                     && original_lender_active() && !d.adapter_active && !d.tile_lease_active && !e.take && !e.clear,
                     "original route was not genuinely jointly paid under earlier exact reservation");
                joint_cycle_=n.cycles;
            }
            if (e.take) {
                need(route_booked_ && had_joint_ && n.cycles>joint_cycle_ && !old_release_ && !recovered_idle_
                     && n.takes==0 && d.scope_live && !d.route_custody_failed_held && command()==route_book_
                     && owner_exact() && d.adapter_active && d.tile_lease_active && d.route_custody_binder_failed
                     && d.route_custody_binder_epoch==route_book_.group
                     && d.adapter_transport_fault && d.slot_transport_fault==mask(route_book_.slot)
                     && d.route_custody_lender_failed_held==mask(route_book_.slot)
                     && !(d.source_prepared&mask(route_book_.slot)) && (d.source_quarantined&mask(route_book_.slot))
                     && d.route_custody_current_safe && !d.route_custody_hard_fault && !d.protocol_fault
                     && !d.route_custody_integrity_fault && !d.source_release_fire
                     && !e.reserve && !e.joint && !e.clear && !d.route_custody_ack_valid,
                     "new selector application was not the exact current retained old scope");
                apply_cycle_=n.cycles;
            }
            if (d.route_custody_failed_held) {
                need(route_booked_ && had_joint_ && n.takes==1 && d.scope_live && d.scope_valid
                     && d.route_mask==mask(route_book_.slot) && visible()==route_book_
                     && !d.route_custody_ready && !e.reserve && !e.joint && !e.clear && !d.route_bind_valid && !d.bind_ready,
                     "terminal failed selector did not retain immutable old route with ordinary flow shut");
            }
            if (d.route_custody_ack_valid) {
                need(n.takes==1 && n.acks==0 && d.route_custody_failed_held
                     && n.cycles>apply_cycle_+1u && ack()==Ack{route_book_,true,true,0} && !e.take,
                     "typed ACK was invented before separate registered selector-state observation");
            }
            if (e.clear) {
                need(route_booked_ && had_joint_ && old_release_ && recovered_idle_ && n.cycles>idle_cycle_
                     && !d.route_custody_failed_held && !owner_exact() && d.scope_live && !e.reserve && !e.joint
                     && !d.tile_lease_active && !d.adapter_active && !d.adapter_transport_fault && !d.source_release_fire,
                     "ordinary clear occurred without later real old inactive sample and true adapter/tile idle");
            }
            if (old_release_ && !recovered_idle_ && !(d.source_lease_active&mask(route_book_.slot))) {
                recovered_idle_=true;
                idle_cycle_=n.cycles;
            }
            if (genuine_checked_release()) {
                old_release_=true;
                ++n.exact_old_releases;
            }
            if (e.reserve) {
                route_book_=candidate(); route_booked_=true;
                reserve_cycle_=n.cycles;
            }
            if (e.joint) had_joint_=true;
            if (e.clear) {
                route_booked_=false; had_joint_=false; old_release_=false; recovered_idle_=false;
            }
            held_public_=d.bind_valid && !d.bind_ready;
            if (held_public_) { held_candidate_=candidate(); held_context_=d.bind_context_ok!=0; }
            held_route_=d.route_bind_valid && !d.route_bind_ready;
            if (held_route_) held_route_tuple_=visible();
            held_ack_=d.route_custody_ack_valid && !d.route_custody_ack_ready;
            if (held_ack_) held_receipt_=ack();
            n.reserves+=unsigned(e.reserve); n.joints+=unsigned(e.joint); n.clears+=unsigned(e.clear);
            n.release_pulses+=unsigned(d.source_release_fire!=0); n.apply_pulses+=unsigned(d.route_custody_apply!=0);
            n.takes+=unsigned(e.take); n.acks+=unsigned(e.ack);
            n.public_bind_held+=unsigned(held_public_); n.route_bind_held+=unsigned(held_route_);
            n.ack_held+=unsigned(held_ack_);
        }
        ctx_.timeInc(1); d.clk=1; d.eval();
        ctx_.timeInc(1); d.clk=0; settle();
        ++n.cycles;
        return e;
    }

    bool original_lender_active() const {
        const auto bit=mask(route_book_.slot);
        return owner_exact() && (d.source_prepared&bit) && !(d.source_quarantined&bit);
    }
    void quiet_custody() {
        settle();
        need(!d.route_custody_take && !d.route_custody_ack_valid,"unexpected custody take or ACK");
    }
    void quiet_route() {
        settle();
        need(!d.scope_reserve_fire && !d.route_joint_fire && !d.route_bind_valid && !d.bind_ready && !d.scope_clear_fire,
             "unearned stock bind/clear on isolated old route");
    }

    void reserve(const Key& x) {
        drive_bind(x); d.bind_valid=1; d.bind_context_ok=1;
        d.route_bind_ready=0;
        settle();
        need(d.scope_reserve_fire && !d.bind_ready && !d.route_joint_fire && !d.scope_live && !d.scope_valid,
             "ordinary exact source should reserve privately before native route");
        const auto e=tick();
        need(e.reserve && !e.joint && !e.take && d.scope_valid && !d.scope_live && visible()==x,
             "real private reservation did not capture full source/map tuple");
    }

    void join(const Key& x) {
        d.route_bind_ready=1;
        settle();
        need(d.route_joint_fire && d.bind_ready && !d.scope_live && visible()==x,
             "reserved exact route did not actually join");
        const auto e=tick();
        d.bind_valid=0; d.route_bind_ready=0;
        d.adapter_active=1; d.tile_lease_active=1;
        settle();
        need(e.joint && !e.reserve && !e.take && d.scope_live && !d.route_custody_failed_held
             && d.route_mask==mask(x.slot) && visible()==x && !d.protocol_fault,
             "live route was not the actual held original source joint");
    }

    void bind(const Key& x,bool held) {
        reserve(x);
        if (held) {
            for (unsigned i=0;i<3;++i) {
                settle();
                need(d.route_bind_valid && !d.bind_ready && visible()==x && !d.scope_live,
                     "reserved route leaked acceptance or changed while stock not ready");
                tick();
            }
            d.adapter_transport_fault=1;
            settle();
            need(d.route_bind_valid && !d.bind_ready && visible()==x && d.slot_transport_fault==mask(x.slot),
                 "new transport trouble withdrew a previously held ordinary route");
            tick();
            d.adapter_transport_fault=0;
        }
        join(x);
    }

    void failure_facts(const Key& x) {
        // Model only the scoped, already-earned P126/P125 lower facts.
        d.adapter_active=1; d.tile_lease_active=1; d.adapter_transport_fault=1;
        d.route_custody_binder_failed=1; d.route_custody_binder_epoch=x.group;
        d.route_custody_lender_failed_held=mask(x.slot);
        d.route_custody_current_safe=1; d.route_custody_hard_fault=0;
        set_source(x.slot,x.source,true,false,true);
        drive_apply(x);
    }

    void take(const Key& x) {
        settle();
        need(d.route_custody_ready && !d.route_custody_take && !d.route_custody_ack_valid && visible()==x,
             "expected retained selected quarantine vetoed an otherwise exact ready cut");
        d.route_custody_apply=1; d.route_custody_permit=1;
        settle();
        need(d.route_custody_ready && d.route_custody_take && !d.route_custody_ack_valid,
             "exact current live pulse did not take or illegally ACKed early");
        const auto e=tick();
        d.route_custody_apply=0;
        settle();
        need(e.take && !e.ack && d.route_custody_failed_held && d.scope_live && visible()==x
             && !d.route_custody_ack_valid && !d.route_custody_integrity_fault,
             "selected failed state was absent or ACK was not separately observed");
    }

    void check_ack(const Key& x) {
        settle();
        need(d.route_custody_ack_valid && d.route_custody_failed_held && visible()==x
             && ack()==Ack{x,true,true,0},"wrong registered ACK key/metadata/transition after apply");
    }

    void receive_ack(const Key& x) {
        check_ack(x);
        d.route_custody_ack_ready=1;
        const auto e=tick();
        d.route_custody_ack_ready=0;
        quiet_custody(); quiet_route();
        need(e.ack && !e.take && d.route_custody_failed_held && n.acks==1,"lower ACK payment freed/repeated the route");
    }
};

void positive(Totals& t,const Key& x,bool hold,std::string_view label) {
    Bench h(label);
    h.prime(); h.bind(x,hold);
    h.drive_apply(x); h.d.route_custody_permit=1;
    for (unsigned i=0;i<2;++i) {
        h.quiet_custody(); h.quiet_route();
        h.need(!h.d.route_custody_ready && h.d.scope_live && !h.d.route_custody_failed_held,
               "ordinary live scope alone minted failed custody");
        h.tick();
    }
    h.failure_facts(x);
    h.d.route_custody_permit=0;
    h.d.route_custody_ack_ready=1;
    // A real selected historical fault is expected; no general old
    // health veto may make the special administrative route impossible.
    for (unsigned i=0;i<4;++i) {
        h.quiet_custody(); h.quiet_route();
        h.need(h.d.route_custody_ready && h.d.adapter_transport_fault && h.d.slot_transport_fault==mask(x.slot)
               && !h.d.protocol_fault && !h.d.route_custody_integrity_fault
               && h.d.scope_live && !h.d.route_custody_failed_held && h.n.takes==0,
               "expected historical selected quarantine or permit/ack ready incorrectly blocked local eligibility");
        h.tick();
    }
    h.d.route_custody_ack_ready=hold?0:1;
    h.take(x);
    h.d.route_custody_ack_ready=0;
    // The later witness uses selected RTL state, not live admin payload.
    h.drive_apply(different(x,8));
    h.tick();
    for (unsigned i=0;i<5;++i) {
        h.check_ack(x); h.quiet_route();
        h.need(h.d.slot_transport_fault==mask(x.slot) && !h.d.protocol_fault
               && !h.d.route_custody_integrity_fault && h.n.takes==1 && h.n.acks==0,
               "real old selected quarantine or ACK changed while held");
        h.tick();
    }
    h.receive_ack(x);
    const Key peer=newer(x,1-x.slot);
    h.set_source(peer.slot,peer.source,true,true,false);
    h.drive_bind(peer); h.d.bind_valid=1; h.d.bind_context_ok=1; h.d.route_bind_ready=1;
    h.drive_apply(x);
    for (unsigned i=0;i<4;++i) {
        h.quiet_custody(); h.quiet_route(); h.tick();
        h.need(h.visible()==x && h.d.slot_transport_fault==mask(x.slot) && h.d.route_custody_failed_held
               && !h.d.route_custody_ready && h.n.joints==1 && h.n.acks==1 && h.n.clears==0,
               "eligible independent peer changed/borrowed the failed source route");
    }
    t.tally(h.n);
}

void early(Totals& t) {
    for (unsigned k=0;k<3;++k) {
        Bench h(k==0?"premature pulse before real reservation":
                  k==1?"premature pulse while reserved original route is genuinely held":
                       "premature pulse on actual old joint edge");
        h.prime();
        if (k!=0) {
            h.reserve(a);
            h.tick();
            h.need(h.d.route_bind_valid && h.d.scope_valid && !h.d.scope_live,
                   "wanted actual reserved held route for early-boundary test");
        }
        h.drive_apply(a); h.d.route_custody_apply=1; h.d.route_custody_permit=1;
        h.quiet_custody();
        h.need(!h.d.route_custody_ready && !h.d.route_custody_failed_held,
               "unaccepted reservation was treated as live old custody");
        if (k==2) h.join(a);
        else h.tick();
        h.d.route_custody_apply=0;
        h.need(h.d.route_custody_integrity_fault && !h.d.protocol_fault
               && !h.d.route_custody_failed_held && h.n.takes==0,"early pulse was not diagnosed independently");
        if (k==0) h.bind(a,false);
        if (k==1) h.join(a);
        h.failure_facts(a);
        h.quiet_route(); h.quiet_custody();
        h.need(!h.d.route_custody_ready && h.d.scope_live && h.n.joints==1,
               "later genuine bind silently upgraded earlier rejected custody");
        h.tick();
        t.tally(h.n);
    }
}

void wrong_key(Totals& t) {
    for (unsigned k=0;k<10;++k) {
        Bench h(k==9?"exact key without its independent pulse permit":
                     "mutable candidate cannot replace registered selected key/ranges");
        h.prime(); h.bind(b,k%2==0); h.failure_facts(b);
        if (k<9) h.drive_apply(different(b,k));
        h.drive_bind(a); // No bind VALID: new candidate wires are not route ownership.
        h.d.route_custody_apply=1; h.d.route_custody_permit=(k<9);
        h.quiet_custody(); h.quiet_route();
        h.need(h.d.scope_live && h.visible()==b && h.d.slot_transport_fault==2
               && bool(h.d.route_custody_ready)==(k==9),
               "wrong full source, member or aperture identity/permit affected old custody");
        const auto rejected=h.tick();
        h.d.route_custody_apply=0; h.drive_apply(b); h.d.route_custody_permit=1;
        h.quiet_custody(); h.quiet_route(); h.tick();
        h.need(!rejected.take && !rejected.ack && h.d.route_custody_integrity_fault && !h.d.protocol_fault
               && !h.d.route_custody_ready && h.d.scope_live && !h.d.route_custody_failed_held,
               "invalid optional pulse populated a readback or reopened with later exact fields");
        t.tally(h.n);
    }
}

void break_current(Bench& h,unsigned field) {
    switch (field) {
    case 0: h.d.adapter_transport_fault=0; break;
    case 1: h.d.route_custody_binder_failed=0; break;
    case 2: h.d.route_custody_binder_epoch^=0x80000000u; break;
    case 3: h.d.tile_lease_active=0; break;
    case 4: h.d.adapter_active=0; break;
    case 5: h.set_source(1,b.source,false,false,true); break;
    case 6: h.set_source(1,b.source^0x80000000u,true,false,true); break;
    case 7: h.d.source_prepared|=2; break;
    case 8: h.d.source_quarantined&=1; break;
    case 9: h.d.route_custody_lender_failed_held=0; break;
    case 10: h.d.route_custody_lender_failed_held=3; break;
    case 11: h.d.route_custody_current_safe=0; break;
    case 12: h.d.route_custody_hard_fault=1; break;
    default: h.d.media_open=0; break;
    }
}

void current_deny(Totals& t) {
    {
        Bench h("a current hard veto without an actual apply pulse does not spend proof");
        h.prime(); h.bind(b,true); h.failure_facts(b);
        h.d.route_custody_hard_fault=1; h.d.route_custody_permit=1;
        for (unsigned i=0;i<3;++i) {
            h.quiet_custody(); h.quiet_route();
            h.need(!h.d.route_custody_ready && !h.d.route_custody_integrity_fault
                   && h.d.scope_live && h.d.slot_transport_fault==2,"direct current hard was conflated with old quarantine/spend");
            h.tick();
        }
        h.d.route_custody_hard_fault=0;
        h.take(b); h.tick(); h.receive_ack(b);
        t.tally(h.n);
    }
    for (unsigned k=0;k<14;++k) {
        Bench h("exact admin but a selected still-bound raw/current prerequisite is false");
        h.prime(); h.bind(b,false); h.failure_facts(b);
        const bool prior_protocol=k==4 || k==5 || k==6;
        break_current(h,k);
        h.d.route_custody_apply=1; h.d.route_custody_permit=1;
        h.quiet_custody(); h.quiet_route();
        h.need(!h.d.route_custody_ready && !h.d.route_custody_failed_held && !h.d.protocol_fault,
               "current guard should deny already on the preedge, independently of sticky diagnoses");
        const auto denied=h.tick();
        h.d.route_custody_apply=0; h.d.media_open=1; h.failure_facts(b);
        h.quiet_custody(); h.quiet_route();
        h.need(!denied.take && !denied.ack && h.d.route_custody_integrity_fault
               && (bool(h.d.protocol_fault)==prior_protocol) && h.d.scope_live && !h.d.route_custody_failed_held
               && !h.d.route_custody_ready && h.visible()==b,
               "current lost lease/safety was turned into ACK/clear or masked as selected historical transport");
        h.tick();
        t.tally(h.n);
    }
}

void release_faults(Totals& t) {
    for (unsigned release : {1u,3u}) {
        Bench h("healthy LIVE cannot check a peer-only or both-lender release");
        h.prime(); h.bind(b,false);
        h.d.tile_lease_active=0; // Otherwise normal selected release would be legal.
        h.d.source_release_fire=release;
        h.quiet_custody(); h.quiet_route();
        h.need(!h.d.protocol_fault,"old register fault unexpectedly predicted current peer release");
        h.tick();
        h.need(h.d.protocol_fault && h.n.exact_old_releases==0,"wrong peer pulse not classified on the sampled edge");
        h.d.source_release_fire=0; h.d.adapter_active=0;
        h.set_source(1,0,false,false,false);
        for (unsigned i=0;i<3;++i) {
            h.quiet_route(); h.quiet_custody(); h.tick();
            h.need(h.d.protocol_fault && h.d.scope_live && h.visible()==b && !h.d.route_custody_failed_held
                   && h.n.exact_old_releases==0 && h.n.clears==0,"peer/simultaneous release armed selected clear");
        }
        t.tally(h.n);
    }
    for (unsigned release : {1u,2u,3u}) {
        Bench h("actual incoming release pulse conflicts with prospective failed custody");
        h.prime(); h.bind(b,true); h.failure_facts(b);
        h.d.source_release_fire=release;
        h.d.route_custody_apply=1; h.d.route_custody_permit=1;
        h.quiet_custody(); h.quiet_route();
        h.need(!h.d.route_custody_ready && !h.d.protocol_fault
               && h.d.slot_transport_fault==2,"new cut depended on retired fault rather than current actual release boundary");
        h.tick();
        h.d.source_release_fire=0; h.d.route_custody_apply=0;
        h.quiet_custody(); h.quiet_route(); h.tick();
        h.need(h.d.route_custody_integrity_fault && h.d.protocol_fault && h.d.scope_live
               && !h.d.route_custody_failed_held && h.n.exact_old_releases==0 && h.n.clears==0,
               "selected/peer/both release and custody were silently co-issued");
        t.tally(h.n);
    }
    for (unsigned release : {1u,2u,3u}) {
        Bench h("failed route must not qualify even an otherwise well-shaped selected old release");
        h.prime(); h.bind(b,false); h.failure_facts(b); h.take(b);
        h.d.tile_lease_active=0; // Challenge LIVE-only qualification of old release.
        h.d.source_release_fire=release;
        h.quiet_custody(); h.quiet_route(); h.tick();
        h.need(h.d.protocol_fault && h.d.route_custody_integrity_fault && h.n.exact_old_releases==0,
               "failed-state release was accepted before any later owner/adapter loss");
        h.d.source_release_fire=0; h.d.adapter_active=0;
        h.set_source(1,0,false,false,false);
        for (unsigned i=0;i<4;++i) {
            h.quiet_custody(); h.quiet_route(); h.tick();
            h.need(h.d.protocol_fault && h.d.route_custody_integrity_fault && h.d.route_custody_failed_held
                   && h.d.scope_live && h.visible()==b && h.n.exact_old_releases==0 && h.n.acks==0 && h.n.clears==0,
                   "FAILED_ROUTE_CUSTODY became an ordinary checked release or lost its frozen tuple");
        }
        t.tally(h.n);
    }
}

void post_apply(Totals& t) {
    for (unsigned k=0;k<5;++k) {
        Bench h("one later current observation edge can veto ACK, not undo real failed selector");
        h.prime(); h.bind(a,k%2!=0); h.failure_facts(a); h.take(a);
        switch (k) {
        case 0: h.d.route_custody_hard_fault=1; break;
        case 1: h.d.route_custody_current_safe=0; break;
        case 2: h.d.route_custody_binder_epoch^=0x80000000u; break;
        case 3: h.set_source(a.slot,a.source,false,false,true); break;
        default: h.d.route_custody_apply=1; break;
        }
        h.d.route_custody_ack_ready=1;
        h.quiet_custody(); h.quiet_route();
        const auto blocked=h.tick();
        h.need(!blocked.ack && !blocked.take && h.d.route_custody_integrity_fault
               && h.d.route_custody_failed_held && h.visible()==a,"postapply late veto invented success or rolled back custody");
        h.d.route_custody_apply=0; h.failure_facts(a);
        for (unsigned i=0;i<4;++i) {
            h.quiet_custody(); h.quiet_route(); h.tick();
            h.need(h.d.route_custody_failed_held && h.d.scope_live && h.visible()==a
                   && h.n.takes==1 && h.n.acks==0 && h.n.clears==0,"restored current mask retried observation or freed old route");
        }
        t.tally(h.n);
    }
}

void held_ack(Totals& t) {
    Bench h("registered ACK stays exact across later scoped hard and unrelated peer");
    h.prime(); h.bind(b,true); h.failure_facts(b); h.take(b);
    h.tick(); h.check_ack(b); h.tick();
    h.d.route_custody_hard_fault=1; h.d.route_custody_current_safe=0;
    h.d.route_custody_binder_epoch^=0x80000000u;
    h.set_source(0,a.source+17,true,false,false);
    h.drive_bind(a); h.d.bind_valid=1;
    h.drive_apply(a); h.d.route_custody_apply=1; h.d.route_custody_permit=0;
    for (unsigned i=0;i<6;++i) {
        h.check_ack(b); h.quiet_route();
        h.need(!h.d.route_custody_take && !h.d.route_custody_ready && h.d.slot_transport_fault==2,
               "new candidate or hard fault retracted/misrouted the offered ACK");
        h.tick();
        h.d.route_custody_apply=0;
    }
    h.failure_facts(b);
    // This models only the lower consumer choosing READY after restoration,
    // not a mounted coordinator authorizing an unsafe upper result.
    h.receive_ack(b);
    h.need(h.d.route_custody_integrity_fault && h.d.route_custody_failed_held
           && h.n.takes==1 && h.n.acks==1 && h.n.clears==0,"retained ACK erased new fault or reopened scope");
    t.tally(h.n);
}

void checked_old_release(Bench& h,const Key& old,bool illegal_optional_pulse) {
    h.d.tile_lease_active=0;
    h.d.source_release_fire=mask(old.slot);
    h.drive_apply(old); h.d.route_custody_apply=illegal_optional_pulse;
    h.d.route_custody_permit=illegal_optional_pulse;
    h.quiet_custody(); h.quiet_route();
    h.need(h.d.scope_live && h.d.adapter_active && h.visible()==old && !h.d.protocol_fault,
           "legacy selected checked release did not start from live exact source");
    h.tick();
    h.d.source_release_fire=0; h.d.route_custody_apply=0;
    h.need(h.n.exact_old_releases==1 && !h.d.protocol_fault
           && (bool(h.d.route_custody_integrity_fault)==illegal_optional_pulse)
           && !h.d.route_custody_failed_held,"optional pulse corrupted otherwise valid legacy release bookkeeping");
    h.d.adapter_active=0;
}

void healthy(Totals& t,const Key& old,bool held,bool optional_conflict,bool same_slot) {
    Bench h("legacy exact release, later old idle and fresh generation on either slot");
    h.prime(); h.bind(old,held);
    const Key next=newer(old,same_slot?old.slot:1-old.slot);
    // A different real source can become prepared independently of the
    // selected release; it must not be treated as a second release pulse.
    const unsigned peer=1-old.slot;
    const std::uint32_t peer_epoch=newer(old,peer).source;
    h.set_source(peer,peer_epoch,true,true,false);
    checked_old_release(h,old,optional_conflict);
    for (unsigned i=0;i<2;++i) {
        h.quiet_route(); h.quiet_custody(); h.tick();
        h.need(h.d.scope_live && h.visible()==old && h.n.clears==0,
               "reader thought checked release alone or peer preparation was old inactive");
    }
    h.set_source(old.slot,0,false,false,false);
    h.quiet_route(); h.quiet_custody(); // Inactive level without the later sampled edge cannot clear.
    h.tick();
    h.need(h.d.scope_clear_fire && h.d.scope_live && h.visible()==old,"sampled old idle did not authorize legacy clear");
    h.set_source(old.slot,newer(old,old.slot).source,true,true,false);
    h.set_source(next.slot,next.source,true,true,false);
    h.drive_bind(next); h.d.bind_valid=1; h.d.bind_context_ok=1; h.d.route_bind_ready=1;
    h.settle();
    h.need(h.d.scope_clear_fire && !h.d.scope_reserve_fire && !h.d.route_joint_fire
           && !h.d.bind_ready && h.d.slot_transport_fault==0 && h.visible()==old,
           "fresh epoch same-edge with legitimate clear borrowed old route or fault");
    const auto e=h.tick();
    h.need(e.clear && !e.reserve && !e.joint && !h.d.scope_valid && !h.d.scope_live
           && !h.d.selected_source_epoch && !h.d.route_mask && h.n.clears==1,
           "genuine legacy clear did not go idle before rearming");
    h.reserve(next); h.join(next);
    h.quiet_custody(); h.quiet_route(); h.tick();
    h.need(h.d.scope_live && h.visible()==next && !h.d.protocol_fault && h.n.joints==2
           && h.n.exact_old_releases==1 && h.n.takes==0 && h.n.acks==0,
           "unchanged legacy fresh second bind did not rearm or touched custody");
    t.tally(h.n);
}

void stale_floor(Totals& t) {
    {
        Bench h("selected newer epoch alone cannot substitute a sampled old idle");
        h.prime(); h.bind(b,false); checked_old_release(h,b,false);
        const Key next=newer(b,b.slot);
        h.set_source(next.slot,next.source,true,true,false);
        h.drive_bind(next); h.d.bind_valid=1; h.d.bind_context_ok=1; h.d.route_bind_ready=1;
        for (unsigned i=0;i<5;++i) {
            h.quiet_route(); h.quiet_custody(); h.tick();
            h.need(h.d.scope_live && h.visible()==b && h.n.clears==0 && h.d.slot_transport_fault==0,
                   "new generation was falsely recognized as observed old idle");
        }
        t.tally(h.n);
    }
    for (unsigned k=0;k<6;++k) {
        const Key old=k%2?a:b;
        Bench h("fresh source cannot reuse a stale old execution group or member generation");
        h.prime(); h.bind(old,false); checked_old_release(h,old,false);
        h.set_source(old.slot,0,false,false,false);
        h.quiet_route(); h.tick();
        h.settle();
        h.need(h.d.scope_clear_fire,"actual old owner had not drained in freshness test");
        const auto clear=h.tick();
        h.need(clear.clear && !h.d.scope_valid && !h.d.protocol_fault,"actual old clear not complete");
        Key next=newer(old,1-old.slot);
        h.set_source(next.slot,next.source,true,true,false);
        switch (k) {
        case 0: next.group=old.group; break;
        case 1: next.seq=pack(half(old.seq,0),half(next.seq,1)); break;
        case 2: next.seq=pack(half(next.seq,0),half(old.seq,1)); break;
        case 3:
            next.seq=pack(0xf1234611u,0xf1234611u); break;
        case 4: next.source^=0x80000000u; break;
        default: next.source=0; h.set_source(next.slot,0,true,true,false); break;
        }
        h.drive_bind(next); h.d.bind_valid=1; h.d.bind_context_ok=1; h.d.route_bind_ready=1;
        for (unsigned i=0;i<4;++i) {
            h.quiet_route(); h.quiet_custody();
            h.need(!h.d.scope_valid && !h.d.protocol_fault && h.n.joints==1 && h.n.reserves==1,
                   "stale or non-distinct actual captured freshness floor reopened after old clear");
            h.tick();
        }
        t.tally(h.n);
    }
}

} // namespace

int main(int argc,char** argv) {
    try {
        if (argc<1 || argc>2) throw std::runtime_error("at most one isolated case selector");
        const std::string_view mode=argc==2?argv[1]:"";
        std::string_view label;
        Totals t;
        if (mode.empty() && argc==1) {
            label="default";
            positive(t,a,false,"fast original route retains failed slot A");
            positive(t,b,true,"held original route retains failed slot B with distinct metadata");
        } else if (mode=="--early") {
            label="early"; early(t);
        } else if (mode=="--wrong-key") {
            label="wrong_key"; wrong_key(t);
        } else if (mode=="--current-deny") {
            label="current_deny"; current_deny(t);
        } else if (mode=="--release-faults") {
            label="release_faults"; release_faults(t);
        } else if (mode=="--post-apply") {
            label="post_apply"; post_apply(t);
        } else if (mode=="--held-ack") {
            label="held_ack"; held_ack(t);
        } else if (mode=="--healthy") {
            label="healthy"; healthy(t,a,true,false,true); healthy(t,b,false,true,true); healthy(t,a,false,false,false);
        } else if (mode=="--stale-floor") {
            label="stale_floor"; stale_floor(t);
        } else throw std::runtime_error("unknown isolated selector");
        std::cout<<"PASS dxa_resident_source_select_failed_custody_"<<label
                 <<" checks="<<t.checks<<" cycles="<<t.cycles<<" cases="<<t.cases
                 <<" reserves="<<t.reserves<<" joints="<<t.joints<<" clears="<<t.clears
                 <<" release_pulses="<<t.release_pulses<<" exact_old_releases="<<t.exact_old_releases
                 <<" apply_pulses="<<t.apply_pulses<<" takes="<<t.takes<<" acks="<<t.acks
                 <<" public_bind_held="<<t.public_bind_held<<" route_bind_held="<<t.route_bind_held
                 <<" ack_held="<<t.ack_held<<'\n';
        return 0;
    } catch (const std::exception& e) {
        std::cerr<<"FAIL dxa_resident_source_select_failed_custody: "<<e.what()<<'\n';
        return 1;
    }
}

// SPDX-License-Identifier: Apache-2.0
//
// Standalone P125 coordinator regression. All predecessor, lender and lower
// pins are modeled; neither a mounted lender nor physical media is tested here.
#include "VVX_dxa_failed_source_lender_custody_owner.h"

#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <string_view>

namespace {

constexpr unsigned applied_retained = 0, bad_command = 1, unsafe = 2;
constexpr unsigned full_progress = 0xfff;
constexpr std::uint32_t prior_tag = 0x83a7fe21u, admin_tag = 0xed13964bu;

struct Key {
    std::uint32_t slot, source, group, base, end;
    bool operator==(const Key& x) const {
        return slot==x.slot && source==x.source && group==x.group && base==x.base && end==x.end;
    }
};

struct Lender {
    std::uint64_t epoch;
    unsigned live, prepared, loaned, failed, writes, b_paid;
    bool operator==(const Lender& x) const {
        return epoch==x.epoch && live==x.live && prepared==x.prepared && loaned==x.loaned
            && failed==x.failed && writes==x.writes && b_paid==x.b_paid;
    }
};

struct Admin {
    std::uint32_t tag, proof_tag;
    Key key;
    bool operator==(const Admin& x) const {
        return tag==x.tag && proof_tag==x.proof_tag && key==x.key;
    }
};

struct Lower {
    Key key;
    unsigned status, before, after;
    bool operator==(const Lower& x) const {
        return key==x.key && status==x.status && before==x.before && after==x.after;
    }
};

struct Result {
    Admin admin;
    unsigned status, before, after, failed;
    bool operator==(const Result& x) const {
        return admin==x.admin && status==x.status && before==x.before && after==x.after && failed==x.failed;
    }
};

constexpr Key a{0,0x81a0f63du,0xa8311073u,0x00003000u,0x00003080u};
constexpr Key b{1,0xdd10f63du,0xea8b2473u,0x7fffff80u,0x80000000u};
constexpr Lender pre_a{a.source,1,1,1,0,3,1};
constexpr Lender pre_b{(std::uint64_t{b.source}<<32)|a.source,3,3,2,0,15,3};

Key different(Key x, unsigned field) {
    switch (field) {
    case 0: x.slot ^= 1u; break;
    case 1: x.source ^= 0x80000000u; break;
    case 2: x.group ^= 0x80000000u; break;
    case 3: x.base ^= 0x80u; break;
    default: x.end ^= 0x80u; break;
    }
    return x;
}

struct Totals {
    unsigned checks=0, cycles=0, cases=0, prior_pays=0, prior_status0_pulses=0, commands=0,
             applies=0, observed_acks=0, results=0, lower_held=0, public_held=0, statuses=0;
    void tally(const Totals& x) {
        checks+=x.checks; cycles+=x.cycles; cases+=x.cases; prior_pays+=x.prior_pays;
        prior_status0_pulses+=x.prior_status0_pulses; commands+=x.commands; applies+=x.applies;
        observed_acks+=x.observed_acks; results+=x.results; lower_held+=x.lower_held;
        public_held+=x.public_held; statuses|=x.statuses;
    }
};
struct Edge { bool command, apply, ack, result; };

VerilatedContext* setup(VerilatedContext& c) {
    c.threads(1);
    c.assertOn(true);
    return &c;
}

class Bench {
    VerilatedContext c_;
    bool witnessed_prior_ = false, held_lower_ = false, held_public_ = false, held_command_ = false;
    Lower saved_lower_{};
    Result saved_public_{};
    Admin saved_command_{}, sampled_command_{};
    unsigned prior_cycle_ = 0, command_cycle_ = 0, apply_cycle_ = 0, ack_cycle_ = 0;

public:
    VVX_dxa_failed_source_lender_custody_owner d{setup(c_)};
    Totals n;
    const Key owner;
    const Lender original;
    const std::string_view label;

    Bench(Key k, Lender local, std::string_view name) : owner(k), original(local), label(name) {
        n.cases=1;
        d.clk=0; d.reset=1; d.maintenance_paid=0;
        drive_prior({},0,0,0);
        d.bound_scope_live=0; drive_scope({});
        d.scope_current_safe=0; d.transport_hard_fault=0;
        drive_raw({});
        d.cmd_valid=0; drive_cmd({});
        d.lower_apply_allowed=0; d.lower_result_valid=0; drive_ack({});
        d.result_ready=0;
        tick(); tick();
        d.reset=0; d.bound_scope_live=1; drive_scope(owner);
        d.scope_current_safe=1; drive_raw(original);
        no_traffic();
        need(!d.cmd_ready && !d.busy && !d.parked && !d.protocol_fault,"owner not cold");
    }

    ~Bench() { d.final(); }

    void need(bool yes, std::string_view why) {
        ++n.checks;
        if (!yes)
            throw std::runtime_error(std::string(label)+" cycle "+std::to_string(n.cycles)+": "+std::string(why));
    }

    void settle() { d.eval(); }

    void drive_scope(Key k) {
        d.bound_slot=k.slot; d.bound_source_epoch=k.source; d.bound_group_epoch=k.group;
        d.bound_source_base=k.base; d.bound_source_end=k.end;
    }

    void drive_prior(Key k, unsigned status, unsigned progress, std::uint32_t tag=prior_tag) {
        d.maintenance_slot=k.slot; d.maintenance_source_epoch=k.source;
        d.maintenance_group_epoch=k.group; d.maintenance_source_base=k.base;
        d.maintenance_source_end=k.end; d.maintenance_status=status;
        d.maintenance_progress=progress; d.maintenance_tag=tag;
    }

    void drive_raw(const Lender& x) {
        d.lender_epoch=x.epoch; d.lender_live=x.live; d.lender_prepared=x.prepared;
        d.lender_loaned=x.loaned; d.lender_failed_held=x.failed;
        d.lender_write_paid=x.writes; d.lender_b_paid=x.b_paid;
    }

    void drive_cmd(const Admin& x) {
        d.cmd_tag=x.tag; d.cmd_maintenance_tag=x.proof_tag; d.cmd_slot=x.key.slot;
        d.cmd_source_epoch=x.key.source; d.cmd_group_epoch=x.key.group;
        d.cmd_source_base=x.key.base; d.cmd_source_end=x.key.end;
    }

    void drive_ack(const Lower& x) {
        d.lower_result_slot=x.key.slot; d.lower_result_source_epoch=x.key.source;
        d.lower_result_group_epoch=x.key.group; d.lower_result_source_base=x.key.base;
        d.lower_result_source_end=x.key.end; d.lower_result_status=x.status;
        d.lower_result_before_prepared=x.before; d.lower_result_after_prepared=x.after;
    }

    Key scope() const {
        return {d.bound_slot,d.bound_source_epoch,d.bound_group_epoch,d.bound_source_base,d.bound_source_end};
    }
    Key lower_target() const {
        return {d.lower_slot,d.lower_source_epoch,d.lower_group_epoch,d.lower_source_base,d.lower_source_end};
    }
    Lender raw() const {
        return {d.lender_epoch,d.lender_live,d.lender_prepared,d.lender_loaned,d.lender_failed_held,
                d.lender_write_paid,d.lender_b_paid};
    }
    Admin command() const {
        return {d.cmd_tag,d.cmd_maintenance_tag,{d.cmd_slot,d.cmd_source_epoch,d.cmd_group_epoch,
                d.cmd_source_base,d.cmd_source_end}};
    }
    Lower lower_response() const {
        return {{d.lower_result_slot,d.lower_result_source_epoch,d.lower_result_group_epoch,
                 d.lower_result_source_base,d.lower_result_source_end},d.lower_result_status,
                d.lower_result_before_prepared,d.lower_result_after_prepared};
    }
    Result outward() const {
        return {{d.result_tag,d.result_maintenance_tag,{d.result_slot,d.result_source_epoch,
                 d.result_group_epoch,d.result_source_base,d.result_source_end}},d.result_status,
                d.result_before_prepared,d.result_after_prepared,d.result_failed_held};
    }

    Admin exact_cmd() const { return {admin_tag,prior_tag,owner}; }
    Lender changed() const {
        auto x=original;
        const unsigned selected=1u<<owner.slot;
        x.prepared &= ~selected;
        x.loaned &= ~selected;
        x.failed |= selected;
        return x;
    }
    Lower exact_ack() const { return {owner,applied_retained,original.prepared,changed().prepared}; }

    Edge tick() {
        settle();
        const Edge e{bool(d.cmd_valid && d.cmd_ready),bool(d.lower_apply),
                     bool(d.lower_result_valid && d.lower_result_ready),bool(d.result_valid && d.result_ready)};
        if (!d.reset) {
            need(!held_command_ || (d.cmd_valid && command()==saved_command_),"driver changed held admin tuple");
            need(!held_lower_ || (d.lower_result_valid && lower_response()==saved_lower_),"driver changed refused lower head");
            need(!held_public_ || (d.result_valid && outward()==saved_public_),"old public receipt was withdrawn or changed");
            need(!d.lower_result_ready || d.lower_result_valid,"unoffered lower head was made ready");
            if (e.command) {
                need(witnessed_prior_ && n.cycles>prior_cycle_ && !d.maintenance_paid && n.commands==0
                     && !e.apply && !e.ack && !d.result_valid && !d.transport_hard_fault,
                     "admin was accepted without a distinct earlier correct predecessor");
                sampled_command_=command();
                command_cycle_=n.cycles;
            }
            if (e.apply) {
                need(n.commands==1 && n.applies==0 && n.cycles>command_cycle_ && !e.ack
                     && !d.lower_result_valid && !d.result_valid && !e.command,
                     "mutation occurred without the one previously accepted admin");
                need(sampled_command_==exact_cmd() && lower_target()==owner && scope()==owner
                     && d.bound_scope_live && d.scope_current_safe && !d.transport_hard_fault
                     && d.lower_apply_allowed && raw()==original,"apply was not current exact owner under independent permission");
                apply_cycle_=n.cycles;
            }
            if (e.ack) {
                need(n.applies==1 && n.observed_acks==0 && n.cycles>apply_cycle_ && !d.result_valid
                     && !e.apply && !e.command && scope()==owner && d.bound_scope_live
                     && d.scope_current_safe && !d.transport_hard_fault,
                     "lower receipt paid without earlier actual pulse/current scope");
                need(raw()==changed() && lower_response()==exact_ack(),"lower acknowledgement misbound shape or raw lender image");
                ack_cycle_=n.cycles;
            }
            if (d.result_valid) {
                const auto y=outward();
                need(n.commands==1 && n.results==0 && y.admin==sampled_command_ && y.before==original.prepared
                     && !e.apply && !e.ack,"public result misbound original command or predecessor tuple");
                if (y.status==applied_retained) {
                    need(n.applies==1 && n.observed_acks==1 && n.cycles>ack_cycle_
                         && y.after==changed().prepared && y.failed==changed().failed,
                         "public success was synthesized before actual registered checked acknowledgement");
                } else {
                    need((y.status==bad_command || y.status==unsafe) && n.observed_acks==0,
                         "denial manufactured lower credit");
                }
                if (e.result) n.statuses|=1u<<y.status;
            }
            held_command_=d.cmd_valid && !d.cmd_ready;
            if (held_command_) saved_command_=command();
            held_lower_=d.lower_result_valid && !d.lower_result_ready;
            if (held_lower_) saved_lower_=lower_response();
            held_public_=d.result_valid && !d.result_ready;
            if (held_public_) saved_public_=outward();
            n.prior_pays+=unsigned(d.maintenance_paid!=0);
            n.prior_status0_pulses+=unsigned(d.maintenance_paid!=0 && d.maintenance_status==0);
            n.commands+=unsigned(e.command);
            n.applies+=unsigned(e.apply);
            n.observed_acks+=unsigned(e.ack);
            n.results+=unsigned(e.result);
            n.lower_held+=unsigned(held_lower_);
            n.public_held+=unsigned(held_public_);
        }
        c_.timeInc(1); d.clk=1; d.eval();
        c_.timeInc(1); d.clk=0; d.eval();
        ++n.cycles;
        return e;
    }

    void no_traffic() {
        settle();
        need(!d.lower_apply && !d.lower_result_ready && !d.result_valid,"unexpected apply/ACK or outward receipt");
    }

    void prior(Key k, unsigned status, unsigned progress, bool known_correct) {
        drive_prior(k,status,progress);
        d.maintenance_paid=1;
        const auto when=n.cycles;
        const auto edge=tick();
        d.maintenance_paid=0;
        need(!edge.command && !edge.apply && !edge.ack && !edge.result,
             "new sampled predecessor overlapped an acceptance or apply");
        if (known_correct) { witnessed_prior_=true; prior_cycle_=when; }
        settle();
    }
    void book() { prior(owner,0,full_progress,true); }

    void take(const Admin& x) {
        drive_cmd(x); d.cmd_valid=1;
        settle();
        need(d.cmd_ready && !d.lower_apply && !d.lower_result_ready && !d.result_valid,
             "earlier predecessor should allow exactly one admin");
        const auto e=tick();
        d.cmd_valid=0;
        need(e.command && !e.apply && !e.ack && !e.result && n.commands==1,"no real original admin transfer");
    }

    void apply() {
        d.lower_apply_allowed=1;
        settle();
        need(d.lower_apply && !d.lower_result_ready && !d.result_valid,"debt-free apply not offered exactly once");
        const auto e=tick();
        need(e.apply && !e.command && !e.ack && !e.result && n.applies==1,"not an actual selected apply edge");
        no_traffic();
    }

    void ack() {
        drive_ack(exact_ack()); d.lower_result_valid=1;
        settle();
        need(d.lower_result_ready && !d.result_valid && !d.lower_apply,"exact completed lower change could not pay");
        const auto e=tick();
        d.lower_result_valid=0;
        need(e.ack && !e.command && !e.apply && !e.result && n.observed_acks==1,"not an actual distinct checked lower pay");
    }

    void expect(unsigned status, const Lender& terminal) {
        settle();
        need(d.result_valid && outward()==Result{sampled_command_,status,original.prepared,terminal.prepared,terminal.failed},
             "wrong retained typed result or changed payload");
    }

    void receive(unsigned status, const Lender& terminal) {
        expect(status,terminal);
        d.result_ready=1;
        const auto e=tick();
        d.result_ready=0;
        no_traffic();
        need(e.result && !e.ack && !e.apply && !e.command && n.results==1 && !d.busy && !d.cmd_ready,
             "original outward receipt did not retire once into tombstone");
    }
};

void positive(Totals& t,Key key,Lender raw,std::string_view label, unsigned raw_wait) {
    Bench h(key,raw,label);
    h.d.lower_apply_allowed=1;
    h.drive_prior(key,0,full_progress);
    h.drive_cmd(h.exact_cmd()); h.d.cmd_valid=1;
    for (unsigned i=0;i<4;++i) {
        h.no_traffic();
        h.need(!h.d.cmd_ready && !h.d.busy,"unpaid predecessor payload created authority");
        h.tick();
    }
    h.book();
    // Those input words were sampled only by the earlier paid receipt.
    h.drive_prior(different(key,1),unsafe,0,prior_tag+17);
    h.d.lower_apply_allowed=0;
    h.take(h.exact_cmd());
    h.drive_cmd({admin_tag+99,prior_tag+71,different(key,2)});
    for (unsigned i=0;i<4;++i) {
        h.no_traffic(); h.tick();
        h.need(h.d.busy && !h.d.cmd_ready && !h.d.parked && h.n.applies==0,
               "lower temporary permission wait paid/apply/fault improperly");
    }
    h.apply();
    h.drive_ack(h.exact_ack()); // No lower VALID yet, despite an exact held payload.
    for (unsigned i=0;i<raw_wait;++i) {
        h.no_traffic(); h.tick();
        h.need(h.raw()==h.original && h.n.applies==1 && h.d.busy && !h.d.parked,"old ledger cannot by itself earn an ACK");
    }
    h.drive_raw(h.changed()); // Modeled lender responds only after the real pulse.
    for (unsigned i=0;i<(raw_wait==0?0u:3u+raw_wait);++i) {
        h.no_traffic(); h.tick();
        h.need(h.raw()==h.changed() && h.n.observed_acks==0 && h.d.busy && !h.d.parked,
               "changed raw lender alone was mistaken for the separately owed result");
    }
    h.ack();
    for (unsigned i=0;i<5;++i) {
        h.expect(applied_retained,h.changed()); h.tick();
    }
    h.receive(applied_retained,h.changed());
    // This one-reset profile remains consumed even if a new admin VALID
    // names the same source and reuses the original lineage.
    h.drive_cmd({admin_tag+1,prior_tag,key}); h.d.cmd_valid=1;
    for (unsigned i=0;i<3;++i) {
        h.no_traffic(); h.tick();
        h.need(!h.d.cmd_ready && h.n.applies==1 && h.n.observed_acks==1,"spent proof or lender reopened");
    }
    h.prior(key,0,full_progress,false);
    h.no_traffic();
    h.need(h.d.parked && h.d.protocol_fault && !h.d.cmd_ready,"replayed paid OK was not fenced");
    t.tally(h.n);
}


void prior_qualification(Totals& t) {
    for (unsigned status=1;status<8;++status) {
        Bench h(b,pre_b,"paid non-OK with all six masks and no independent fault");
        h.drive_cmd(h.exact_cmd()); h.d.cmd_valid=1; h.d.lower_apply_allowed=1;
        h.prior(b,status,full_progress,false);
        for (unsigned i=0;i<3;++i) {
            h.no_traffic();
            h.need(!h.d.cmd_ready && !h.d.busy && !h.d.parked && !h.d.protocol_fault
                   && h.d.scope_current_safe && !h.d.transport_hard_fault && h.raw()==pre_b,
                   "paying a full-mask non-OK was treated as real authority");
            h.tick();
        }
        t.tally(h.n);
    }
    for (unsigned k=0;k<24;++k) {
        Bench h(b,pre_b,"malformed paid OK proof");
        Key candidate=b, scope=b;
        Lender raw=pre_b;
        unsigned progress=full_progress;
        if (k<6) progress&=~(1u<<(2*k));
        else if (k<11) candidate=different(b,k-6);
        else {
            switch (k) {
            case 11: h.d.bound_scope_live=0; break;
            case 12: candidate.base-=64; candidate.end-=64; scope=candidate; break;
            case 13: candidate.base=0x80000000u; candidate.end=0x80000080u; scope=candidate; break;
            case 14: candidate.base=0xffffff80u; candidate.end=0; scope=candidate; break;
            case 15: candidate.source=0; scope=candidate; raw.epoch=pre_a.epoch; break;
            case 16: candidate.group=0; scope=candidate; break;
            case 17: raw.live&=1; break;
            case 18: raw.epoch^=0x8000000000000000ull; break;
            case 19: raw.prepared&=1; break;
            case 20: raw.loaned=0; break;
            case 21: raw.failed=2; break;
            case 22: raw.writes&=7; break;
            default: raw.b_paid&=1; break;
            }
        }
        h.drive_scope(scope); h.drive_raw(raw);
        h.drive_cmd(h.exact_cmd()); h.d.cmd_valid=1; h.d.lower_apply_allowed=1;
        h.prior(candidate,0,progress,false);
        for (unsigned i=0;i<2;++i) {
            h.no_traffic();
            h.need(h.d.parked && h.d.protocol_fault && !h.d.cmd_ready && !h.d.busy,
                   "false OK tuple/shape/mask was not held closed");
            h.tick();
        }
        t.tally(h.n);
    }
    {
        Bench h(b,pre_b,"canonical paid OK while actual hard fault is current");
        h.drive_cmd(h.exact_cmd()); h.d.cmd_valid=1; h.d.lower_apply_allowed=1;
        h.d.transport_hard_fault=1;
        h.prior(b,0,full_progress,false);
        h.d.transport_hard_fault=0;
        h.no_traffic(); h.tick();
        h.need(h.d.parked && !h.d.protocol_fault && !h.d.cmd_ready && !h.d.busy,
               "dropping a hard fault upgraded the earlier inadmissible proof");
        t.tally(h.n);
    }
}

void command_qualification(Totals& t) {
    for (unsigned k=0;k<7;++k) {
        Bench h(b,pre_b,k==6?"unsafe at exact admin acceptance":"foreign admin tuple");
        h.book();
        auto command=h.exact_cmd();
        // A distinct administrative tag is returned verbatim, not borrowed
        // from the original P124 tag or a later candidate.
        command.tag=admin_tag+k+5;
        if (k<5) command.key=different(command.key,k);
        else if (k==5) command.proof_tag^=0x80000000u;
        else h.d.scope_current_safe=0;
        h.d.lower_apply_allowed=1;
        h.take(command);
        const unsigned status=k==6?unsafe:bad_command;
        for (unsigned i=0;i<3;++i) {
            h.expect(status,pre_b);
            h.need(h.raw()==pre_b && h.n.applies==0 && !h.d.protocol_fault
                   && !h.d.lower_apply && !h.d.lower_result_ready,"typed denial touched lender or lower debt");
            h.tick();
        }
        h.receive(status,pre_b);
        h.d.scope_current_safe=1;
        h.drive_cmd(h.exact_cmd()); h.d.cmd_valid=1;
        h.no_traffic(); h.tick();
        h.need(!h.d.cmd_ready && h.n.commands==1 && h.n.results==1,"denied command was actually reopened");
        t.tally(h.n);
    }
}

void apply_denied(Totals& t) {
    {
        Bench h(b,pre_b,"hard fault before the new admin handshake");
        h.book();
        h.drive_cmd(h.exact_cmd()); h.d.cmd_valid=1;
        h.d.transport_hard_fault=1; h.d.lower_apply_allowed=1;
        h.no_traffic();
        h.need(!h.d.cmd_ready,"same-edge hard fault still accepted new admin");
        h.tick();
        h.d.transport_hard_fault=0;
        h.no_traffic(); h.tick();
        h.need(h.d.parked && !h.d.busy && !h.d.cmd_ready && h.n.commands==0,
               "later clear allowed a previously closed scope");
        t.tally(h.n);
    }
    for (unsigned k=0;k<3;++k) {
        Bench h(b,pre_b,k==0?"current execution unsafe as lower allows apply":
                         k==1?"current hard fault as lower allows apply":
                              "retained selected original write proof lost on would-be apply");
        h.book(); h.take(h.exact_cmd());
        for (unsigned i=0;i<3;++i) {
            h.no_traffic(); h.tick();
            h.need(h.d.busy && !h.d.parked && h.n.applies==0,"permission wait gave false apply/park");
        }
        auto observed=pre_b;
        if (k==0) h.d.scope_current_safe=0;
        if (k==1) h.d.transport_hard_fault=1;
        if (k==2) { observed.writes^=8; h.drive_raw(observed); }
        h.d.lower_apply_allowed=1;
        h.no_traffic();
        const auto edge=h.tick();
        h.need(!edge.apply && !edge.ack && h.d.parked && h.n.applies==0
               && (h.d.protocol_fault!=0)==(k==2),"pending admin spent application on current unsafe edge");
        h.receive(unsafe,observed);
        t.tally(h.n);
    }
}

Lender peer_difference(Lender x,unsigned k) {
    switch (k) {
    case 0: x.epoch^=0x80000000ull; break;
    case 1: x.live^=1; break;
    case 2: x.prepared^=1; break;
    case 3: x.loaned^=1; break;
    case 4: x.failed^=1; break;
    case 5: x.writes^=1; break;
    default: x.b_paid^=1; break;
    }
    return x;
}

void raw_drift(Totals& t) {
    for (unsigned k=0;k<10;++k) {
        Bench h(b,pre_b,"accepted proof is not authority after raw scope/peer drift before admin");
        h.book();
        auto raw=pre_b;
        if (k<7) raw=peer_difference(raw,k);
        else if (k==7) raw.epoch^=0x8000000000000000ull;
        else if (k==8) raw.b_paid^=2;
        else h.drive_scope(different(b,2));
        h.drive_raw(raw);
        h.drive_cmd(h.exact_cmd()); h.d.cmd_valid=1; h.d.lower_apply_allowed=1;
        h.no_traffic();
        h.need(!h.d.cmd_ready,"changed exact selected or peer ledger still admitted admin");
        h.tick();
        h.drive_raw(pre_b); h.drive_scope(b);
        h.no_traffic(); h.tick();
        h.need(h.d.parked && h.d.protocol_fault && !h.d.cmd_ready && !h.d.busy
               && h.n.applies==0 && h.n.commands==0,"returning raw values resurrected a refused record");
        t.tally(h.n);
    }
    for (unsigned k=0;k<12;++k) {
        Bench h(b,pre_b,"actual apply but wrong whole raw image before lower reply");
        h.book(); h.take(h.exact_cmd()); h.apply();
        auto raw=h.changed();
        if (k<7) raw=peer_difference(raw,k);
        else {
            switch (k) {
            case 7: raw.writes^=8; break;
            case 8: raw.b_paid^=2; break;
            case 9: raw.prepared|=2; break;
            case 10: raw.loaned|=2; break;
            default: raw.failed&=1; break;
            }
        }
        h.drive_raw(raw);
        h.no_traffic(); h.tick();
        h.need(h.d.parked && h.d.protocol_fault && !h.d.busy && h.n.applies==1 && h.n.observed_acks==0,
               "unearned/partial/foreign raw transition did not stop old action");
        h.drive_raw(h.changed()); h.drive_ack(h.exact_ack()); h.d.lower_result_valid=1;
        h.no_traffic(); h.tick();
        h.need(h.n.observed_acks==0 && h.n.results==0,"restoring fields converted wrong raw mutation into success");
        t.tally(h.n);
    }
    {
        Bench h(b,pre_b,"latched changed raw image cannot roll back while lower ACK is owed");
        h.book(); h.take(h.exact_cmd()); h.apply();
        h.drive_raw(h.changed()); h.no_traffic(); h.tick();
        h.need(h.d.busy && !h.d.parked,"real raw phase not allowed to wait for a lower receipt");
        h.drive_raw(pre_b); h.no_traffic(); h.tick();
        h.need(h.d.parked && h.d.protocol_fault && !h.d.busy && h.n.observed_acks==0,
               "observed whole raw change could roll back while ACK was owed");
        t.tally(h.n);
    }
}

void lower_heads(Totals& t) {
    {
        Bench h(b,pre_b,"early canonical result at would-be first lower APPLY");
        h.book(); h.take(h.exact_cmd());
        h.d.lower_apply_allowed=1;
        h.drive_ack(h.exact_ack()); h.d.lower_result_valid=1;
        h.no_traffic();
        const auto e=h.tick();
        h.need(!e.apply && !e.ack && h.d.parked && h.d.protocol_fault,
               "early aligned lower result created synthetic intent or receipt payment");
        for (unsigned i=0;i<3;++i) {
            h.expect(unsafe,pre_b);
            h.need(!h.d.lower_result_ready && h.n.applies==0,"early original head became valid later");
            h.tick();
        }
        h.receive(unsafe,pre_b);
        t.tally(h.n);
    }
    for (unsigned k=0;k<10;++k) {
        Bench h(b,pre_b,k==0?"authentic-shaped lower result without any changed lender observation":
                             "wrong independent lower acknowledgement despite exact changed lender");
        h.book(); h.take(h.exact_cmd()); h.apply();
        auto reply=h.exact_ack();
        if (k!=0) h.drive_raw(h.changed());
        if (k>0 && k<=5) reply.key=different(reply.key,k-1);
        if (k==6) reply.status=1;
        if (k==7) reply.status=2;
        if (k==8) reply.before^=1;
        if (k==9) reply.after^=2;
        h.drive_ack(reply); h.d.lower_result_valid=1; h.d.result_ready=1;
        h.no_traffic();
        const auto rejected=h.tick();
        h.need(!rejected.ack && !rejected.result && h.d.parked && h.d.protocol_fault && !h.d.busy,
               "foreign lower head did not stop the coordinator before payment");
        if (k==0) h.drive_raw(h.changed()); // That same unchanged head may not requalify.
        for (unsigned i=0;i<4;++i) {
            h.no_traffic(); h.tick();
            h.need(h.lower_response()==reply && h.n.applies==1 && h.n.observed_acks==0 && h.n.results==0,
                   "refused original held lower output was consumed or replayed");
        }
        t.tally(h.n);
    }
}

void late_safety(Totals& t) {
    for (unsigned k=0;k<3;++k) {
        Bench h(b,pre_b,k==0?"current hard transport loss with exact lower ACK":
                         k==1?"current local drain/DCR safety loss with exact lower ACK":
                              "hard fault before the real held ACK appears");
        h.book(); h.take(h.exact_cmd()); h.apply();
        h.drive_raw(h.changed()); h.no_traffic(); h.tick();
        h.need(h.d.busy && !h.d.parked,"new lender state was not retained while awaiting lower payment");
        h.drive_ack(h.exact_ack());
        h.d.lower_result_valid=k==2?0:1;
        h.d.result_ready=1;
        if (k==1) h.d.scope_current_safe=0;
        else h.d.transport_hard_fault=1;
        h.no_traffic();
        const auto e=h.tick();
        h.need(!e.ack && !e.result && !e.apply && h.d.parked && !h.d.busy
               && !h.d.protocol_fault && h.raw()==h.changed(),
               "same-edge new safety loss did not block even an otherwise exact ACK");
        h.d.scope_current_safe=1; h.d.transport_hard_fault=0; h.d.lower_result_valid=1;
        for (unsigned i=0;i<4;++i) {
            h.no_traffic();
            h.need(h.d.parked && !h.d.cmd_ready && h.n.observed_acks==0 && h.n.results==0,
                   "already stopped lower transaction retried after fault or minted public success");
            h.tick();
        }
        t.tally(h.n);
    }
}

void held_result(Totals& t) {
    Bench h(b,pre_b,"earned outward result cannot be retracted by later faults");
    h.book(); h.take(h.exact_cmd()); h.apply();
    h.drive_raw(h.changed()); h.no_traffic(); h.tick();
    h.ack();
    h.expect(applied_retained,h.changed()); h.tick();
    h.d.transport_hard_fault=1; h.d.scope_current_safe=0; h.d.bound_scope_live=0;
    h.drive_scope(a); h.drive_raw(pre_a);
    h.drive_cmd({admin_tag+1,prior_tag,a}); h.d.cmd_valid=1;
    h.drive_ack(h.exact_ack()); h.d.lower_result_valid=1; // Unsolicited duplicate
    for (unsigned i=0;i<6;++i) {
        h.expect(applied_retained,h.changed());
        h.need(!h.d.cmd_ready && !h.d.lower_apply && !h.d.lower_result_ready,
               "late invalid activity changed old result or spent new debt");
        h.tick();
    }
    h.receive(applied_retained,h.changed());
    h.need(h.d.parked && h.d.protocol_fault && h.n.applies==1 && h.n.observed_acks==1 && h.n.results==1,
           "outward receipt erased fault or repeated custody mutation");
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
            positive(t,b,pre_b,"slot B exact low-half exclusive end with prepared A retained",3);
            positive(t,a,pre_a,"slot A with idle peer remains retained, not rearmed",0);
        } else if (mode=="--prior") {
            label="prior"; prior_qualification(t);
        } else if (mode=="--command") {
            label="command"; command_qualification(t);
        } else if (mode=="--apply-denied") {
            label="apply_denied"; apply_denied(t);
        } else if (mode=="--raw-drift") {
            label="raw_drift"; raw_drift(t);
        } else if (mode=="--lower-head") {
            label="lower_head"; lower_heads(t);
        } else if (mode=="--late-safety") {
            label="late_safety"; late_safety(t);
        } else if (mode=="--held-result") {
            label="held_result"; held_result(t);
        } else {
            throw std::runtime_error("unknown standalone selector");
        }
        std::cout<<"PASS dxa_failed_source_lender_custody_owner_"<<label
                 <<" checks="<<t.checks<<" cycles="<<t.cycles<<" cases="<<t.cases
                 <<" prior_pays="<<t.prior_pays<<" prior_status0_pulses="<<t.prior_status0_pulses<<" commands="<<t.commands
                 <<" applies="<<t.applies<<" lower_acks="<<t.observed_acks<<" results="<<t.results
                 <<" lower_held="<<t.lower_held<<" result_held="<<t.public_held<<" status_mask="<<t.statuses<<'\n';
        return 0;
    } catch (const std::exception& e) {
        std::cerr<<"FAIL dxa_failed_source_lender_custody_owner: "<<e.what()<<'\n';
        return 1;
    }
}

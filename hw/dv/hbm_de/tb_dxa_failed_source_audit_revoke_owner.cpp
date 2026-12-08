// SPDX-License-Identifier: Apache-2.0
//
// Standalone P123 owner boundary. The test clocks sampled disposal/ACK
// inputs and the actual owner's public handshakes. The upstream P122,
// lower audited store, fabric and DCR are not instantiated in this unit.
#include "VVX_dxa_failed_source_audit_revoke_owner.h"

#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <string_view>

namespace {

struct Key {
    std::uint32_t slot, source, group, base, end;
    bool operator==(const Key& b) const {
        return slot==b.slot && source==b.source && group==b.group && base==b.base && end==b.end;
    }
};

struct RawAudit {
    std::uint32_t live, qual, revoked;
    std::uint64_t epoch; // [1:0][31:0], slot one is the high word.
    bool operator==(const RawAudit& b) const {
        return live==b.live && qual==b.qual && revoked==b.revoked && epoch==b.epoch;
    }
};

struct Receipt {
    Key key;
    std::uint32_t before, after, status;
    bool operator==(const Receipt& b) const {
        return key==b.key && before==b.before && after==b.after && status==b.status;
    }
};

constexpr Key b{1,0xb29288a1u,0xdd1435b7u,0x7fffff80u,0x80000000u};
constexpr Key a{0,0x392f0081u,0xf0724550u,0x00043800u,0x00043880u};
constexpr RawAudit both_clean{3,3,0,0xb29288a1b29288a1ull};
constexpr RawAudit peer_revoked{3,1,2,0xd1a02aa4392f0081ull};

struct Totals {
    unsigned cases=0, cycles=0, checks=0, disposal_pulses=0, transfers=0, permitted=0, acks=0, results=0;
    unsigned request_held=0, result_held=0, permit_denied=0;
    void tally(const Totals& s) {
        cases+=s.cases; cycles+=s.cycles; checks+=s.checks; disposal_pulses+=s.disposal_pulses;
        transfers+=s.transfers; permitted+=s.permitted; acks+=s.acks; results+=s.results;
        request_held+=s.request_held; result_held+=s.result_held; permit_denied+=s.permit_denied;
    }
};

struct Edge { bool transfer, permit, ack, result; };

VerilatedContext* setup(VerilatedContext& c) {
    c.threads(1);
    c.assertOn(true);
    return &c;
}

class Bench {
    VerilatedContext c;
    bool hold_offer=false, hold_result=false;
    Key previous_offer{};
    Receipt previous_result{};
    unsigned issue_cycle=0, ack_cycle=0;

public:
    VVX_dxa_failed_source_audit_revoke_owner d{setup(c)};
    Totals n;
    const Key selected;
    const RawAudit prior;
    const std::string_view label;

    Bench(Key k, RawAudit r, std::string_view name) : selected(k), prior(r), label(name) {
        n.cases=1;
        d.clk=0; d.reset=1;
        d.disposal_result_paid=0;
        dispose_payload({Key{},0,0,0});
        d.scope_live=0;
        scope(Key{});
        d.snapshot_disposed=0; d.snapshot_valid_mask=0;
        d.scope_revoke_safe=0; d.transport_fault=0;
        raw(RawAudit{});
        d.revoke_ready=0; d.revoke_ack_valid=0;
        ack_payload({Key{},0,0,0});
        d.result_ready=0;
        tick(); tick();
        d.reset=0; d.scope_live=1;
        scope(selected);
        d.snapshot_disposed=1; d.snapshot_valid_mask=0;
        raw(prior);
        quiet();
        need(!d.busy && !d.parked && !d.protocol_fault,"reset not idle");
    }

    ~Bench() { d.final(); }

    void need(bool ok, std::string_view why) {
        ++n.checks;
        if (!ok)
            throw std::runtime_error(std::string(label)+" cycle "+std::to_string(n.cycles)+": "+std::string(why));
    }

    void settle() { d.eval(); }

    void scope(Key k) {
        d.scope_slot=k.slot; d.scope_source_epoch=k.source; d.scope_group_epoch=k.group;
        d.scope_source_base=k.base; d.scope_source_end=k.end;
    }

    void raw(RawAudit r) {
        d.audit_record_live=r.live; d.audit_qualified=r.qual; d.audit_revoked=r.revoked;
        d.audit_record_epoch=r.epoch;
    }

    RawAudit raw_pins() const {
        return {d.audit_record_live,d.audit_qualified,d.audit_revoked,d.audit_record_epoch};
    }

    void dispose_payload(Receipt r) {
        d.disposal_result_slot=r.key.slot; d.disposal_result_source_epoch=r.key.source;
        d.disposal_result_group_epoch=r.key.group; d.disposal_result_source_base=r.key.base;
        d.disposal_result_source_end=r.key.end; d.disposal_result_before_mask=r.before;
        d.disposal_result_after_mask=r.after; d.disposal_result_status=r.status;
    }

    void ack_payload(Receipt r) {
        d.revoke_ack_slot=r.key.slot; d.revoke_ack_source_epoch=r.key.source;
        d.revoke_ack_group_epoch=r.key.group; d.revoke_ack_source_base=r.key.base;
        d.revoke_ack_source_end=r.key.end; d.revoke_ack_before_mask=r.before;
        d.revoke_ack_after_mask=r.after; d.revoke_ack_status=r.status;
    }

    std::uint32_t selected_bit() const { return 1u << selected.slot; }
    RawAudit changed() const {
        return {prior.live,prior.qual & ~selected_bit(),prior.revoked | selected_bit(),prior.epoch};
    }
    Receipt paid_disposal() const { return {selected,1,0,0}; }
    Receipt expected_ack() const { return {selected,prior.qual,changed().qual,0}; }

    Key offer() const {
        return {d.revoke_slot,d.revoke_source_epoch,d.revoke_group_epoch,d.revoke_source_base,d.revoke_source_end};
    }
    Receipt result() const {
        return {{d.result_slot,d.result_source_epoch,d.result_group_epoch,d.result_source_base,d.result_source_end},
                d.result_before_mask,d.result_after_mask,d.result_status};
    }
    Receipt ack_pins() const {
        return {{d.revoke_ack_slot,d.revoke_ack_source_epoch,d.revoke_ack_group_epoch,d.revoke_ack_source_base,
                 d.revoke_ack_source_end},d.revoke_ack_before_mask,d.revoke_ack_after_mask,d.revoke_ack_status};
    }

    Edge tick() {
        settle();
        const bool o=d.revoke_valid, r=d.result_valid;
        const Edge e{o && d.revoke_ready,o && d.revoke_ready && d.revoke_permit,
                     d.revoke_ack_valid && d.revoke_ack_ready,r && d.result_ready};
        if (!d.reset) {
            need(!hold_offer || (o && offer()==previous_offer),"previously held request tuple changed");
            need(!hold_result || (r && result()==previous_result),"previously held paid receipt changed");
            need(!o || (offer()==selected && !r),"offer escaped the selected original scope");
            need(!d.revoke_permit || (o && d.scope_live && d.snapshot_disposed && d.snapshot_valid_mask==0
                   && d.scope_revoke_safe && !d.transport_fault && !d.parked && raw_pins()==prior),
                 "current permit used READY, wrong live inputs, or changed raw record");
            need(!d.revoke_ack_ready || d.revoke_ack_valid,"absent lower VALID asserted READY");
            if (e.permit) {
                need(n.disposal_pulses==1 && n.permitted==0 && !d.disposal_result_paid
                     && !e.ack && !e.result,"issue did not follow an earlier distinct P122 paid pulse");
                issue_cycle=n.cycles;
            }
            if (e.ack) {
                need(n.permitted==1 && n.acks==0 && n.cycles>issue_cycle && !e.transfer && !r
                     && ack_pins()==expected_ack() && raw_pins()==changed() && d.scope_revoke_safe
                     && !d.transport_fault && d.scope_live,
                     "ACK lacked separately owed exact lower raw state/payment and current safety");
                ack_cycle=n.cycles;
            }
            if (r)
                need(n.acks==1 && n.results==0 && n.cycles>ack_cycle && result()==expected_ack(),
                     "result did not report the exact earlier paid ACK");
            hold_offer=o && !d.revoke_ready;
            if (hold_offer) previous_offer=offer();
            hold_result=r && !d.result_ready;
            if (hold_result) previous_result=result();
            n.disposal_pulses+=unsigned(d.disposal_result_paid!=0);
            n.transfers+=unsigned(e.transfer); n.permitted+=unsigned(e.permit);
            n.acks+=unsigned(e.ack); n.results+=unsigned(e.result);
            n.request_held+=unsigned(hold_offer); n.result_held+=unsigned(hold_result);
            n.permit_denied+=unsigned(o && !d.revoke_permit);
        }
        c.timeInc(1);
        d.clk=1; d.eval();
        c.timeInc(1);
        d.clk=0; d.eval();
        ++n.cycles;
        return e;
    }

    void quiet() {
        settle();
        need(!d.revoke_valid && !d.revoke_permit && !d.revoke_ack_ready && !d.result_valid,
             "unexpected request, permission, ACK or result");
    }

    void failed_later() {
        quiet();
        need(d.busy && d.parked && d.protocol_fault && n.acks==0 && n.results==0,
             "invalid proof did not park without spending any ACK/result");
    }

    void disposal(Receipt r) {
        dispose_payload(r);
        d.disposal_result_paid=1;
        tick();
        d.disposal_result_paid=0;
    }

    void check_offer(bool permit) {
        settle();
        need(d.revoke_valid && bool(d.revoke_permit)==permit && offer()==selected
             && !d.revoke_ack_ready && !d.result_valid,"old offered identity/permission not exact");
    }

    void first_offer() {
        d.scope_revoke_safe=0; d.revoke_ready=1;
        disposal(paid_disposal());
        quiet();
        tick(); quiet();
        need(d.busy && !d.parked && n.transfers==0,"real earlier disposal did not wait independently for safety");
        d.revoke_ready=0; d.scope_revoke_safe=1;
        quiet();
        tick(); check_offer(true);
    }

    void issue() {
        d.revoke_ready=1;
        check_offer(true);
        const auto e=tick();
        need(e.transfer && e.permit && !e.ack && !e.result && n.permitted==1 && n.transfers==1,
             "did not take just one true permitted request");
        d.revoke_ready=0;
        quiet();
    }

    void settle_ack() {
        d.scope_revoke_safe=1; // R2 independently re-checks current safety at ACK.
        ack_payload(expected_ack());
        tick(); quiet();
        raw(changed());
        tick(); quiet(); // Actual owner state alone did not admit a response.
        d.result_ready=1;
        d.revoke_ack_valid=1;
        settle();
        need(d.revoke_ack_ready && !d.result_valid && n.acks==0 && n.results==0,
             "original ACK should be accepted now, not an immediate result echo");
        const auto e=tick();
        need(e.ack && !e.result,"ACK and result were not separately paid");
        d.revoke_ack_valid=0;
        d.result_ready=0;
        settle();
        need(d.result_valid && result()==expected_ack(),"missing registered exact result after ACK");
    }

    void settle_result() {
        d.result_ready=1;
        settle();
        need(d.result_valid && result()==expected_ack() && n.results==0,"missing original result at actual READY");
        const auto e=tick();
        quiet();
        need(e.result && n.results==1 && !d.busy,"original result did not finish exactly once");
    }
};

void success(Totals& t, Key key, RawAudit raw_start, std::string_view name) {
    Bench h(key,raw_start,name);
    h.dispose_payload(h.paid_disposal());
    h.d.scope_revoke_safe=1; h.d.revoke_ready=1; h.d.result_ready=1;
    for (unsigned i=0;i<4;++i) {
        h.tick(); h.quiet();
        h.need(!h.d.busy && !h.d.parked && h.n.disposal_pulses==0,"unpaid raw P122 result bought ownership");
    }
    h.d.result_ready=0;
    h.first_offer();
    for (unsigned i=0;i<6;++i) {
        h.tick(); h.check_offer(true);
        h.need(h.n.transfers==0 && h.raw_pins()==raw_start,"READY-low changed raw authorization");
    }
    h.issue();
    h.settle_ack();
    for (unsigned i=0;i<7;++i) {
        h.tick();
        h.need(h.d.result_valid && h.result()==h.expected_ack() && !h.d.protocol_fault
               && h.raw_pins().live==raw_start.live && h.raw_pins().epoch==raw_start.epoch
               && (h.raw_pins().qual ^ raw_start.qual)==h.selected_bit()
               && (h.raw_pins().revoked ^ raw_start.revoked)==h.selected_bit(),
               "peer record, live/epoch, or held selected exact receipt changed");
    }
    h.settle_result();
    h.raw(raw_start);
    h.d.revoke_ready=1; h.d.scope_revoke_safe=1;
    h.disposal(h.paid_disposal()); // same tuple, held instance cannot replay
    h.quiet();
    h.need(!h.d.busy && h.d.parked && h.d.protocol_fault && h.n.transfers==1
           && h.n.permitted==1 && h.n.acks==1 && h.n.results==1,"paid tombstone reran old selected scope");
    t.tally(h.n);
}

void invalid_disposal(Totals& t) {
    const char* cases[]={"wrong P122 slot despite equal numeric epochs","wrong full source epoch",
                         "wrong full execution epoch","wrong source base","wrong exclusive end",
                         "wrong disposed pre-mask","wrong disposed after-mask","typed nonzero P122 status",
                         "actual raw mask still nonzero","snapshot disposal not actually done",
                         "disappearing selected scope","selected raw audit lacks owner record",
                         "actual stored selected full epoch differs","selected raw qualification absent",
                         "selected already revoked","same-edge fabric/DCR veto at original payment"};
    for (unsigned i=0;i<16;++i) {
        Bench h(b,both_clean,cases[i]);
        auto r=h.paid_disposal();
        auto audit=both_clean;
        h.d.scope_revoke_safe=1; h.d.revoke_ready=1;
        switch (i) {
        case 0: r.key.slot=0; break;
        case 1: r.key.source^=0x80000000u; break;
        case 2: r.key.group^=0x80000000u; break;
        case 3: r.key.base^=0x100u; break;
        case 4: r.key.end^=0x100u; break;
        case 5: r.before=3; break;
        case 6: r.after=1; break;
        case 7: r.status=1; break;
        case 8: h.d.snapshot_valid_mask=1; break;
        case 9: h.d.snapshot_disposed=0; break;
        case 10: h.d.scope_live=0; break;
        case 11: audit.live=1; break;
        case 12: audit.epoch^=0x8000000000000000ull; break;
        case 13: audit.qual=1; break;
        case 14: audit.revoked=2; break;
        default: h.d.scope_revoke_safe=0; h.d.transport_fault=1; break;
        }
        h.raw(audit);
        h.disposal(r);
        h.failed_later();
        h.need(h.n.disposal_pulses==1 && h.n.permitted==0 && h.n.transfers==0,"bad P122 proof created debt");
        t.tally(h.n);
    }
    for (unsigned i=0;i<3;++i) {
        Bench h(b,both_clean,"window authority cannot rely on received address equality");
        auto r=h.paid_disposal();
        switch (i) {
        case 0: r.key.base-=64; r.key.end-=64; break; // Only alignment wrong.
        case 1: r.key.base=0x80000000u; r.key.end=0x80000080u; break;
        default: r.key.base=0xffffff80u; r.key.end=0u; break; // Would wrap without widened check.
        }
        h.scope(r.key);
        h.d.scope_revoke_safe=1; h.d.revoke_ready=1;
        h.disposal(r); h.failed_later();
        h.need(h.n.transfers==0,"invalid equal geometry was admitted");
        t.tally(h.n);
    }
}

void safety(Totals& t) {
    const char* cases[]={"DCR live-safe loss while request held","fabric hard fault with READY and safe high",
                         "simultaneous READY, DCR loss and fabric fault","foreign selected scope while held",
                         "peer changes raw audit before active issue"};
    for (unsigned i=0;i<5;++i) {
        Bench h(b,both_clean,cases[i]);
        h.first_offer();
        h.tick();
        if (i==0 || i==2) h.d.scope_revoke_safe=0;
        if (i==1 || i==2) {
            h.d.transport_fault=1;
            h.d.revoke_ready=1;
        }
        if (i==3) h.scope(a);
        if (i==4) h.raw({3,2,0,both_clean.epoch});
        h.check_offer(false);
        h.need(!h.d.protocol_fault,"live loss should veto permit before sticky fault clocks");
        const auto e=h.tick();
        h.need(!e.permit && !e.ack && e.transfer==(i==1 || i==2),"raw transferred offer minted mutation");
        if (!e.transfer) {
            h.check_offer(false);
            h.need(h.d.protocol_fault && h.d.parked,"held veto did not latch sticky");
            h.d.transport_fault=0; h.d.scope_revoke_safe=1;
            h.scope(b); h.raw(both_clean);
            h.tick(); h.check_offer(false);
            h.d.revoke_ready=1;
            const auto f=h.tick();
            h.need(f.transfer && !f.permit,"improved inputs requalified the revoked prior offer");
        }
        h.failed_later();
        h.need(h.n.transfers==1 && h.n.permitted==0,"old raw request was not distinguished from ISSUE");
        t.tally(h.n);
    }
}

void audit_transition(Totals& t) {
    const char* cases[]={"selected authorization changes early while PENDING","real transition reverted before ACK",
                         "peer loses eligibility during actual selected transition","peer epoch field changed",
                         "selected epoch field changed","peer record lost","peer also newly revoked"};
    for (unsigned i=0;i<7;++i) {
        Bench h(b,both_clean,cases[i]);
        if (i==0) {
            h.disposal(h.paid_disposal());
            h.raw(h.changed());
            h.d.scope_revoke_safe=1;
            h.tick(); h.failed_later();
            h.need(h.n.transfers==0,"early raw drop manufactured its own issue");
        } else {
            h.first_offer(); h.issue();
            if (i==1) {
                h.raw(h.changed()); h.tick(); h.quiet();
                h.need(!h.d.parked,"expected raw transition was not usable before ACK");
                h.raw(both_clean); // This older state is no longer valid after observation.
            } else {
                auto raw=h.changed();
                switch (i) {
                case 2: raw.qual=0; break;
                case 3: raw.epoch^=0x0000000080000000ull; break;
                case 4: raw.epoch^=0x8000000000000000ull; break;
                case 5: raw.live=2; break;
                default: raw.revoked|=1u; break;
                }
                h.raw(raw);
            }
            h.tick(); h.failed_later();
            h.raw(h.changed()); h.ack_payload(h.expected_ack()); h.d.revoke_ack_valid=1;
            h.tick(); h.failed_later();
            h.need(h.n.permitted==1 && h.n.acks==0,"restored raw match promoted a failed earlier transition");
        }
        t.tally(h.n);
    }
}

void no_ack(Totals& t) {
    {
        Bench h(b,both_clean,"unowned early exact-looking ACK while request already offered");
        h.first_offer(); h.tick();
        h.ack_payload(h.expected_ack());
        h.d.revoke_ack_valid=1; h.d.revoke_ready=1;
        h.check_offer(false);
        const auto e=h.tick();
        h.failed_later();
        h.need(e.transfer && !e.permit && !e.ack && h.n.permitted==0,"early ACK spent the old request");
        t.tally(h.n);
    }
    const char* cases[]={"claim without actual state update","wrong ACK slot despite equal record epochs",
                         "wrong ACK source epoch","wrong ACK group epoch","wrong ACK base","wrong ACK end",
                         "wrong original count mask","wrong after mask affects peer","non-success terminal",
                         "new fabric hard fault on exact ACK ready edge",
                         "DCR safe loss on exact ACK ready edge without fabric fault",
                         "simultaneous fabric and DCR loss on exact ACK ready edge",
                         "lost original selected authority at exact ACK"};
    for (unsigned i=0;i<13;++i) {
        Bench h(b,both_clean,cases[i]);
        h.first_offer(); h.issue();
        if (i!=0) h.raw(h.changed());
        h.tick(); h.quiet();
        auto alleged=h.expected_ack();
        switch (i) {
        case 0: break; // stale actual mask, despite self-reported before/after
        case 1: alleged.key.slot=0; break;
        case 2: alleged.key.source^=0x80000000u; break;
        case 3: alleged.key.group^=0x80000000u; break;
        case 4: alleged.key.base^=0x100u; break;
        case 5: alleged.key.end^=0x100u; break;
        case 6: alleged.before=2; break;
        case 7: alleged.after=0; break;
        case 8: alleged.status=1; break;
        case 9: h.d.transport_fault=1; break;
        case 10: h.d.scope_revoke_safe=0; break;
        case 11: h.d.transport_fault=1; h.d.scope_revoke_safe=0; break;
        default: h.d.scope_group_epoch^=0x80000000u; break;
        }
        h.ack_payload(alleged);
        h.d.revoke_ack_valid=1; h.d.result_ready=1;
        h.quiet();
        h.need(!h.d.parked,"observed bad head must not rely on already latched fault");
        h.tick(); h.failed_later();
        h.raw(h.changed()); h.scope(b); h.d.transport_fault=0; h.d.scope_revoke_safe=1;
        for (unsigned j=0;j<3;++j) {
            h.need(h.d.revoke_ack_valid && h.ack_pins()==alleged,"test would retract an invalid stalled lower ACK");
            h.tick(); h.failed_later();
        }
        h.need(h.n.permitted==1 && !h.n.acks && !h.n.results,"refused held ACK was upgraded");
        t.tally(h.n);
    }
    {
        Bench h(b,both_clean,"DCR safe loss before any owed lower ACK is offered");
        h.first_offer(); h.issue();
        h.d.scope_revoke_safe=0;
        h.tick(); h.failed_later();
        h.d.scope_revoke_safe=1; h.raw(h.changed()); h.ack_payload(h.expected_ack());
        h.d.revoke_ack_valid=1;
        h.tick(); h.failed_later();
        h.need(h.n.permitted==1 && h.n.acks==0,"renewed safety recovered a previously faulted owed ACK");
        t.tally(h.n);
    }
}

void late_held(Totals& t) {
    Bench h(a,peer_revoked,"genuine paid response held across new faults and raw state changes");
    h.first_offer(); h.issue(); h.settle_ack();
    h.tick();
    h.d.transport_fault=1; h.d.scope_revoke_safe=0;
    h.raw({1,2,1,0x7bad00de392f0081ull});
    h.scope(b);
    h.settle();
    h.need(h.d.result_valid && h.result()==h.expected_ack() && !h.d.parked,
           "same-edge new fault or later raw state retracted registered receipt");
    for (unsigned i=0;i<5;++i) {
        h.tick();
        h.need(h.d.parked && h.d.protocol_fault && h.d.result_valid && h.result()==h.expected_ack()
               && !h.d.revoke_valid && !h.d.revoke_ack_ready,"accrued immutable result depended on fresh authority");
    }
    h.settle_result();
    h.need(h.d.parked && h.d.protocol_fault && h.n.acks==1 && h.n.results==1 && h.n.permitted==1,
           "old result debit cleared fault or reopened an owner");
    t.tally(h.n);
}

} // namespace

int main(int argc, char** argv) {
    try {
        if (argc<1 || argc>2) throw std::runtime_error("expected at most one isolated selector");
        const std::string_view mode=argc==2?argv[1]:"";
        Totals t;
        std::string_view label;
        if (mode.empty() && argc==1) {
            label="default";
            success(t,b,both_clean,"slot B 11->01 while same numeric epoch peer remains eligible");
            success(t,a,peer_revoked,"slot A 01->00 while peer tombstone remains");
        } else if (mode=="--wrong-disposal") {
            label="wrong_disposal"; invalid_disposal(t);
        } else if (mode=="--live-gates") {
            label="live_gates"; safety(t);
        } else if (mode=="--audit-transition") {
            label="audit_transition"; audit_transition(t);
        } else if (mode=="--bad-ack") {
            label="bad_ack"; no_ack(t);
        } else if (mode=="--held-result") {
            label="held_result"; late_held(t);
        } else {
            throw std::runtime_error("unknown isolated selector");
        }
        std::cout<<"PASS dxa_failed_source_audit_revoke_owner_"<<label
                 <<" checks="<<t.checks<<" cycles="<<t.cycles<<" cases="<<t.cases
                 <<" disposal_pulses="<<t.disposal_pulses<<" request_transfers="<<t.transfers
                 <<" permitted="<<t.permitted<<" acks="<<t.acks<<" results="<<t.results
                 <<" request_held="<<t.request_held<<" result_held="<<t.result_held
                 <<" permit_denied="<<t.permit_denied<<'\n';
        return 0;
    } catch (const std::exception& e) {
        std::cerr<<"FAIL dxa_failed_source_audit_revoke_owner: "<<e.what()<<'\n';
        return 1;
    }
}

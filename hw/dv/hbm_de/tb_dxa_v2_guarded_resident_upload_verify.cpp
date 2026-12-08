// SPDX-License-Identifier: Apache-2.0
//
// Unit boundary only. This drives explicit observed c0 accepts and trusted
// lender status; it does not implement the original AXI owner, P91, or a PHY.
#include "VVX_dxa_v2_guarded_resident_upload_verify.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {
using Beat = std::array<uint32_t,16>;
constexpr unsigned read_op=0,write_op=1;
constexpr unsigned ok=0,media=1,corrected=2,mismatch=3,source_transport=4;
constexpr unsigned aslot=0,bslot=1;
constexpr uint32_t aepoch=0x10,bepoch=0x20;
constexpr std::array<uint32_t,2> base{{0x3000,0x3080}};
constexpr unsigned bit(unsigned i) { return 1u<<i; }
constexpr uint32_t beat(unsigned slot,unsigned half) { return (base[slot]>>6)+half; }
constexpr uint32_t lane_epoch(uint64_t packed,unsigned slot) { return uint32_t(packed>>(32u*slot)); }
constexpr uint64_t put_epoch(uint64_t packed,unsigned slot,uint32_t epoch) {
    const unsigned p=32u*slot;
    return (packed&~(uint64_t{0xffffffffu}<<p))|(uint64_t{epoch}<<p);
}
constexpr unsigned put_paid(unsigned packed,unsigned slot,unsigned paid) {
    return (packed&~(3u<<(2u*slot)))|(paid<<(2u*slot));
}

Beat pattern(uint32_t seed) {
    Beat r{};
    for (unsigned i=0;i<r.size();++i)
        r[i]=(seed+0xad319425u*i)^(0x91607237u>>(i%19u));
    return r;
}
template <class W> void push(W& pin,const Beat& b) {
    for (unsigned i=0;i<b.size();++i)
        pin[i]=b[i];
}
template <class W> Beat peek(const W& pin) {
    Beat b{};
    for (unsigned i=0;i<b.size();++i)
        b[i]=pin[i];
    return b;
}

struct Read { uint32_t address; unsigned tag; };
struct Counts {
    unsigned arms=0,writes=0,commands=0,reads=0,returns=0,reports=0,releases=0;
};

struct Test {
    VerilatedContext context;
    VVX_dxa_v2_guarded_resident_upload_verify d{&context};
    unsigned checks=0,cycles=0,cases=0;
    Counts n;
    std::string phase;
    std::array<std::array<Beat,2>,2> payload{};

    void need(bool ok_now,const char* why) {
        ++checks;
        if (!ok_now)
            throw std::runtime_error(phase+" cycle "+std::to_string(cycles)+
                                     " check "+std::to_string(checks)+": "+why);
    }

    void step() {
        d.clk=0;
        d.eval();
        const unsigned arm=d.reset ? 0u : unsigned(d.fill_arm_fire);
        const unsigned release=d.reset ? 0u : unsigned(d.fill_checked_release_fire);
        if (!d.reset) {
            n.arms+=unsigned(bool(arm&1u))+unsigned(bool(arm&2u));
            n.writes+=unsigned(bool(d.c0_write_fire));
            n.commands+=unsigned(d.audit_cmd_valid&&d.audit_cmd_ready);
            n.reads+=unsigned(d.guard_req_valid&&d.guard_req_ready);
            n.returns+=unsigned(d.guard_rsp_valid&&d.guard_rsp_ready);
            n.reports+=unsigned(d.audit_rsp_valid&&d.audit_rsp_ready);
            n.releases+=unsigned(bool(release&1u))+unsigned(bool(release&2u));
        }
        context.timeInc(1);
        d.clk=1;
        d.eval();

        // Stand-in registered lender: only the already sampled physical
        // observation pulses change its live scope on this same clock.
        for (unsigned s=0;s<2;++s) {
            if (arm&bit(s)) {
                d.fill_lease_epoch=put_epoch(d.fill_lease_epoch,s,lane_epoch(d.fill_arm_epoch,s));
                d.fill_lease_active|=bit(s);
            }
            if (release&bit(s)) {
                d.fill_lease_epoch=put_epoch(d.fill_lease_epoch,s,0);
                d.fill_lease_active&=~bit(s);
                d.fill_source_prepared&=~bit(s);
                d.fill_source_b_paid&=~bit(s);
                d.fill_source_write_paid_mask=put_paid(d.fill_source_write_paid_mask,s,0);
            }
        }
        d.fill_arm_fire=0;
        d.fill_checked_release_fire=0;
        d.c0_write_fire=0;
        context.timeInc(1);
        d.clk=0;
        d.eval();
        ++cycles;
    }

    template <class Pred> void until(Pred pred,const char* why) {
        d.eval();
        for (unsigned i=0;i<40&&!pred();++i)
            step();
        need(pred(),why);
    }

    void reset(const char* name) {
        phase=name;
        ++cases;
        d.reset=1;
        d.media_open=0;
        d.common_transport_fault=0;
        d.source_transport_fault=0;
        d.fill_arm_fire=0;
        d.fill_arm_epoch=0;
        d.fill_lease_active=0;
        d.fill_lease_epoch=0;
        d.fill_source_prepared=0;
        d.fill_source_b_paid=0;
        d.fill_source_write_paid_mask=0;
        d.fill_quarantined=0;
        d.fill_checked_release_fire=0;
        d.bulk_aw_active=0;
        d.bulk_aw_window=0;
        d.c0_write_fire=0;
        d.c0_write_op=write_op;
        d.c0_write_beat=0;
        push(d.c0_write_data,Beat{});
        d.c0_write_strobe=0;
        d.audit_cmd_valid=0;
        d.audit_cmd_slot=0;
        d.audit_cmd_source_epoch=0;
        d.audit_rsp_ready=0;
        d.guard_req_ready=0;
        d.guard_rsp_valid=0;
        d.guard_rsp_op=read_op;
        d.guard_rsp_tag=0;
        push(d.guard_rsp_data,Beat{});
        d.guard_rsp_error=0;
        d.guard_rsp_corrected=0;
        payload={};
        step();
        step();
        d.reset=0;
        d.eval();
        need(!d.audit_active&&!d.audit_guard_owed&&!d.audit_common_fault&&
             !d.audit_slot_transport_fault&&!d.audit_slot_parked&&!d.qualified_source&&
             !d.qualified_epoch&&!d.audit_cmd_ready&&!d.guard_req_valid&&
             !d.guard_rsp_ready&&!d.audit_rsp_valid,
             "cold reset advertised old qualification or raw issue capacity");
    }

    void arm(uint32_t ae,uint32_t be) {
        d.media_open=1;
        const unsigned requested=unsigned(ae!=0)|(unsigned(be!=0)<<1);
        need(requested!=0&&!(d.fill_lease_active&requested),"test tried to rearm a live old source");
        const auto prior=n.arms;
        if (ae!=0)
            d.fill_arm_epoch=put_epoch(d.fill_arm_epoch,aslot,ae);
        if (be!=0)
            d.fill_arm_epoch=put_epoch(d.fill_arm_epoch,bslot,be);
        d.fill_arm_fire=requested;
        step();
        need((d.fill_lease_active&requested)==requested&&
             n.arms==prior+unsigned(ae!=0)+unsigned(be!=0)&&
             !d.audit_common_fault&&!d.audit_slot_transport_fault,
             "actual accepted lender arm was not recorded without transport poison");
    }

    void observe_write(unsigned window,uint32_t address,const Beat& data) {
        const auto prior=n.writes;
        d.bulk_aw_active=1;
        d.bulk_aw_window=window;
        d.c0_write_beat=address;
        d.c0_write_op=write_op;
        d.c0_write_strobe=~uint64_t{0};
        push(d.c0_write_data,data);
        d.c0_write_fire=1;
        step();
        need(n.writes==prior+1&&!d.audit_common_fault&&!d.audit_slot_transport_fault,
             "true scoped (or disjoint ordinary) c0 observation faulted the audit");
    }

    void fill(unsigned slot,uint32_t seed,bool upper=true) {
        payload[slot][0]=pattern(seed);
        payload[slot][1]=pattern(seed^0x3b11d3u);
        observe_write(bit(slot),beat(slot,0),payload[slot][0]);
        if (upper)
            observe_write(bit(slot),beat(slot,1),payload[slot][1]);
    }

    void old_full_pay(unsigned slot) {
        d.fill_source_write_paid_mask=put_paid(d.fill_source_write_paid_mask,slot,3);
        d.eval();
    }

    void old_b(unsigned slot,bool prepared) {
        d.fill_source_b_paid|=bit(slot);
        if (prepared)
            d.fill_source_prepared|=bit(slot);
        d.bulk_aw_active=0;
        d.bulk_aw_window=0;
        d.eval();
    }

    void deposit(unsigned slot,uint32_t seed) {
        fill(slot,seed);
        old_full_pay(slot);
        old_b(slot,true);
    }

    void present(unsigned slot,uint32_t epoch) {
        d.audit_cmd_slot=slot;
        d.audit_cmd_source_epoch=epoch;
        d.audit_cmd_valid=1;
        d.eval();
    }

    void no_admit(unsigned ticks,unsigned old_verified) {
        const auto prior=n;
        for (unsigned i=0;i<ticks;++i) {
            need(d.audit_cmd_valid&&!d.audit_cmd_ready&&!d.audit_active&&!d.audit_guard_owed&&
                 !d.guard_req_valid&&!d.audit_rsp_valid&&d.qualified_source==old_verified&&
                 !d.audit_common_fault&&!d.audit_slot_transport_fault,
                 "unqualified, stale or not-original-B-ready source began an audit or gained authority");
            step();
        }
        need(n.commands==prior.commands&&n.reads==prior.reads&&n.returns==prior.returns&&
             n.reports==prior.reports,"refused audit spent a command, lower or terminal edge");
    }

    void take_command() {
        const auto before=n.commands;
        d.eval();
        need(d.audit_cmd_valid&&d.audit_cmd_ready&&!d.audit_active&&
             !d.audit_guard_owed&&!d.guard_req_valid&&!d.audit_rsp_valid,
             "expected one previously-qualified lender tuple at audit admission");
        step();
        d.audit_cmd_valid=0;
        d.eval();
        need(n.commands==before+1&&d.audit_active&&d.guard_req_valid&&!d.audit_cmd_ready&&
             !d.audit_guard_owed&&!d.audit_rsp_valid,
             "exact command acceptance did not expose first READ without inventing debt");
    }

    Read read_offer(unsigned slot,unsigned half) {
        until([&]{return d.guard_req_valid;},"expected actual previous-booked audit READ offer");
        need(d.guard_req_beat==beat(slot,half)&&d.guard_req_op==read_op&&
             !d.guard_req_strobe&&peek(d.guard_req_data)==Beat{}&&!d.audit_guard_owed,
             "audit offer did not carry exact canonical READ and selected address");
        return {d.guard_req_beat,d.guard_req_tag};
    }

    Read take_read(unsigned slot,unsigned half) {
        const auto before=n.reads;
        const auto read=read_offer(slot,half);
        d.guard_req_ready=1;
        step();
        d.guard_req_ready=0;
        d.eval();
        need(n.reads==before+1&&d.audit_guard_owed&&!d.guard_req_valid&&!d.audit_rsp_valid,
             "one actual READ admission did not create one debt");
        return read;
    }

    void show_return(const Read& prior,const Beat& data,bool is_corrected,bool is_error) {
        d.guard_rsp_valid=1;
        d.guard_rsp_op=read_op;
        d.guard_rsp_tag=prior.tag;
        push(d.guard_rsp_data,data);
        d.guard_rsp_corrected=is_corrected;
        d.guard_rsp_error=is_error;
        d.eval();
    }

    void take_return(const Read& prior,const Beat& data,bool is_corrected=false,bool is_error=false) {
        const auto before=n.returns;
        show_return(prior,data,is_corrected,is_error);
        need(d.guard_rsp_ready&&d.audit_guard_owed,"exact registered owned READ return was not payable");
        step();
        d.guard_rsp_valid=0;
        d.eval();
        need(n.returns==before+1&&!d.audit_guard_owed,"one actual matching return did not settle one debt");
    }

    void normal_reads(unsigned slot) {
        const auto lo=take_read(slot,0);
        for (unsigned i=0;i<4;++i) {
            need(d.audit_guard_owed&&!d.guard_req_valid&&!d.audit_rsp_valid,
                 "issued upper or audit completion while first real READ still owed");
            step();
        }
        take_return(lo,payload[slot][0]);
        need(!d.guard_req_valid&&!d.audit_rsp_valid,"lower comparison bypassed upper proof");
        const auto hi=take_read(slot,1);
        need(lo.tag!=hi.tag&&lo.address+1==hi.address,"two exact audit beats lost distinct echo or address order");
        take_return(hi,payload[slot][1]);
    }

    void report_is(unsigned slot,uint32_t epoch,unsigned status,unsigned matched,
                   unsigned paid,bool fault_address,unsigned failed_half,unsigned prefix) {
        need(d.audit_rsp_valid&&d.audit_active&&!d.audit_guard_owed&&!d.guard_req_valid&&
             !d.audit_cmd_ready&&d.audit_rsp_slot==slot&&d.audit_rsp_source_epoch==epoch&&
             d.audit_rsp_status==status&&d.audit_rsp_match_mask==matched&&
             d.audit_rsp_issued_mask==paid&&d.audit_rsp_paid_mask==paid&&
             d.audit_rsp_prefix_bytes==prefix&&bool(d.audit_rsp_fault_beat_valid)==fault_address&&
             d.audit_rsp_fault_beat==(fault_address ? beat(slot,failed_half) : 0u),
             "held audit record lost original identity, shape, clean prefix or accepted debt count");
    }

    void take_report(unsigned after_qualified) {
        const auto before=n.reports;
        d.audit_rsp_ready=1;
        step();
        d.audit_rsp_ready=0;
        d.eval();
        need(n.reports==before+1&&!d.audit_active&&!d.audit_rsp_valid&&!d.guard_req_valid&&
             !d.audit_guard_owed&&d.qualified_source==after_qualified,
             "original report did not retire once or minted incorrect selected authority");
    }

    void report(unsigned slot,uint32_t epoch,unsigned status,unsigned matched,
                unsigned paid,bool fault_address,unsigned failed_half,unsigned prefix,
                unsigned old_qualified,unsigned new_qualified) {
        until([&]{return d.audit_rsp_valid;},"expected held exact original audit terminal");
        for (unsigned i=0;i<5;++i) {
            report_is(slot,epoch,status,matched,paid,fault_address,failed_half,prefix);
            need(d.qualified_source==old_qualified,"audit result VALID alone changed a lease qualification");
            step();
        }
        report_is(slot,epoch,status,matched,paid,fault_address,failed_half,prefix);
        take_report(new_qualified);
    }

    void verify_ok(unsigned slot,uint32_t epoch,unsigned before) {
        present(slot,epoch);
        take_command();
        normal_reads(slot);
        report(slot,epoch,ok,3,3,false,0,128,before,before|bit(slot));
        need(lane_epoch(d.qualified_epoch,slot)==epoch,
             "unchanged earlier group of deposits supplied the source qualification epoch");
    }

    void checked_release(unsigned slot,uint32_t epoch,unsigned remaining) {
        need(d.qualified_source&bit(slot),"test asked to release a source without prior qualification");
        need(lane_epoch(d.fill_lease_epoch,slot)==epoch,"test changed actual identity before original checked release");
        const auto before=n.releases;
        d.fill_checked_release_fire=bit(slot);
        step();
        need(n.releases==before+1&&d.qualified_source==remaining&&!lane_epoch(d.qualified_epoch,slot)&&
             !d.audit_common_fault&&!d.audit_slot_transport_fault,
             "exact checked release failed to drop only old selected verification");
    }

    void healthy() {
        reset("old original B withheld, current source verifies once, exact release and newer arm");
        arm(aepoch,bepoch);
        observe_write(0,0x355,pattern(0x99121)); // genuine observation on ordinary outside path
        d.bulk_aw_active=0;
        deposit(aslot,0x178711fe);
        fill(bslot,0x23a9a0b1);
        old_full_pay(bslot);
        present(bslot,bepoch);
        no_admit(9,0);
        old_b(bslot,true); // original authoritative lender, not a public response inferred here
        take_command();
        normal_reads(bslot);
        report(bslot,bepoch,ok,3,3,false,0,128,0,2);
        need(!lane_epoch(d.qualified_epoch,aslot)&&lane_epoch(d.qualified_epoch,bslot)==bepoch&&
             !d.audit_slot_parked&&!d.audit_common_fault,
             "B qualification borrowed A's concurrently resident evidence");
        verify_ok(aslot,aepoch,2);
        checked_release(bslot,bepoch,1);
        arm(0,bepoch+1);
        deposit(bslot,0xdc12348u);
        verify_ok(bslot,bepoch+1,1);
        checked_release(aslot,aepoch,2);
        need(n.arms==3&&n.writes==7&&n.commands==3&&n.reads==6&&
             n.returns==6&&n.reports==3&&n.releases==2,
             "healthy boundary accounting did not reflect genuine observation/handshake count");
    }

    void failed_upper(unsigned reason) {
        reset(reason==mismatch ? "canonical clean upper data mismatch and healthy peer"
              : reason==corrected ? "typed corrected upper never qualifies even when equal"
                                  : "typed upper media error waits for exact owed identity");
        const auto before=n;
        arm(aepoch,bepoch);
        deposit(aslot,0x34913a7);
        deposit(bslot,0x915284c);
        present(bslot,bepoch);
        take_command();
        const auto lo=take_read(bslot,0);
        take_return(lo,payload[bslot][0]);
        const auto hi=take_read(bslot,1);
        Beat image=payload[bslot][1];
        if (reason==mismatch)
            image[7]^=0x80000000u;
        else if (reason==media)
            image=Beat{};
        take_return(hi,image,reason==corrected,reason==media);
        need(d.audit_slot_parked==2&&!d.audit_slot_transport_fault&&!d.audit_common_fault&&
             !d.qualified_source&&!d.qualified_epoch,
             "canonical source audit failure was translated into shared or successful authority");
        report(bslot,bepoch,reason,1,3,true,1,64,0,0);
        verify_ok(aslot,aepoch,0);
        need(d.audit_slot_parked==2&&!d.audit_common_fault&&n.commands==before.commands+2&&
             n.reads==before.reads+4&&n.returns==before.returns+4&&n.reports==before.reports+2&&
             n.releases==before.releases,"failed selected audit leaked to or stole healthy peer custody");
    }

    void late_report_fault() {
        reset("independent live fault after already exposed OK receipt");
        arm(aepoch,bepoch);
        deposit(aslot,0x1671);
        deposit(bslot,0x8930);
        present(bslot,bepoch);
        take_command();
        normal_reads(bslot);
        report_is(bslot,bepoch,ok,3,3,false,0,128);
        d.source_transport_fault=2;
        d.eval();
        need(d.audit_slot_transport_fault==2&&d.audit_slot_parked==2&&!d.audit_common_fault,
             "current selected ownership fault was invisible or closed unrelated path");
        report(bslot,bepoch,ok,3,3,false,0,128,0,0);
        need(lane_epoch(d.qualified_epoch,bslot)==0,
             "late held OK consumed under fault minted a source qualification");
        verify_ok(aslot,aepoch,0);
    }

    void active_fault() {
        reset("independently live fault cannot retract held genuine audit request");
        arm(0,bepoch);
        deposit(bslot,0x553126f);
        present(bslot,bepoch);
        take_command();
        const auto original=read_offer(bslot,0);
        d.source_transport_fault=2;
        d.eval();
        for (unsigned i=0;i<5;++i) {
            const auto current=read_offer(bslot,0);
            need(current.tag==original.tag&&current.address==original.address&&
                 d.audit_active&&d.audit_slot_transport_fault==2&&!d.audit_common_fault,
                 "live scope fault changed previously exposed exact old request");
            step();
        }
        const auto accepted=take_read(bslot,0);
        need(accepted.tag==original.tag,"held true guard tuple changed on its accepted edge");
        take_return(accepted,payload[bslot][0]);
        need(!d.guard_req_valid,"transport-stop incorrectly offered a fresh upper READ");
        report(bslot,bepoch,source_transport,0,1,false,0,0,0,0);
        need(d.audit_slot_parked==2&&!d.audit_common_fault&&!d.qualified_source,
             "drained true old guard payment under fault authorized new work");
    }

    void stale_epoch() {
        reset("audited old checked release, new full source epoch, stale command stays held");
        arm(0,bepoch);
        deposit(bslot,0x6a088f9);
        verify_ok(bslot,bepoch,0);
        checked_release(bslot,bepoch,0);
        arm(0,bepoch+1);
        deposit(bslot,0x901d12e);
        present(bslot,bepoch);
        no_admit(12,0);
        // A stale READY-low offer must stay immutable, not be swapped for
        // a fresh tuple in the same run.
    }

    void raw_gates() {
        reset("raw B-paid and both writes but no authoritative PREPARED");
        arm(0,bepoch);
        fill(bslot,0x195339b0);
        old_full_pay(bslot);
        // B can be paid without PREPARED. Suppress the separate quarantine
        // signal here to exercise the PREPARED comparator independently.
        old_b(bslot,false);
        present(bslot,bepoch);
        no_admit(10,0);

        reset("stand-in old ready record is insufficient without both actual captures");
        arm(0,bepoch);
        fill(bslot,0x56ad32c,false);
        old_full_pay(bslot);
        old_b(bslot,true); // injected inconsistent observation; not valid P104 evidence
        present(bslot,bepoch);
        no_admit(10,0);
    }

    void early_held_head() {
        reset("unowned held exact-shaped early guard head cannot be upgraded after take");
        arm(0,bepoch);
        deposit(bslot,0x1a8e61f);
        present(bslot,bepoch);
        take_command();
        const auto offered=read_offer(bslot,0);
        show_return(offered,payload[bslot][0],false,false);
        need(d.audit_common_fault&&!d.guard_rsp_ready&&!d.audit_guard_owed,
             "unowed current head was accepted before the actual old offer");
        for (unsigned i=0;i<5;++i) {
            const auto current=read_offer(bslot,0);
            need(current.tag==offered.tag&&!d.guard_rsp_ready&&!d.audit_rsp_valid,
                 "shared fault revoked the old offer or incorrectly paid the refused head");
            step();
        }
        const auto accepted=take_read(bslot,0);
        need(accepted.tag==offered.tag&&d.audit_guard_owed,"old request failed to create true owed debt");
        for (unsigned i=0;i<8;++i) {
            need(d.guard_rsp_valid&&!d.guard_rsp_ready&&d.audit_guard_owed&&d.audit_common_fault&&
                 !d.audit_rsp_valid&&!d.guard_req_valid&&!d.qualified_source,
                 "earlier refused head later paid or manufactured a terminal/qualification");
            step();
        }
        need(n.reads==1&&!n.returns&&!n.reports,"bad head changed paid lease/media accounting");
    }
};
} // namespace

int main(int argc,char** argv) {
    try {
        if (argc>2)
            throw std::runtime_error("usage: [--raw-gates|--stale-epoch|--early-held-head]");
        const std::string mode=argc==2 ? argv[1] : "normal";
        Test t;
        t.context.commandArgs(argc,argv);
        t.context.assertOn(true);
        if (mode=="normal") {
            t.healthy();
            t.failed_upper(mismatch);
            t.failed_upper(corrected);
            t.failed_upper(media);
            t.late_report_fault();
            t.active_fault();
        } else if (mode=="--raw-gates") {
            t.raw_gates();
        } else if (mode=="--stale-epoch") {
            t.stale_epoch();
        } else if (mode=="--early-held-head") {
            t.early_held_head();
        } else {
            throw std::runtime_error("unknown resident upload audit unit mode "+mode);
        }
        t.d.final();
        std::cout<<"P111_RESIDENT_UPLOAD_UNIT PASS checks="<<t.checks<<" cycles="<<t.cycles
                 <<" cases="<<t.cases<<" arms="<<t.n.arms<<" c0_writes="<<t.n.writes
                 <<" commands="<<t.n.commands<<" reads="<<t.n.reads
                 <<" returns="<<t.n.returns<<" reports="<<t.n.reports
                 <<" releases="<<t.n.releases<<'\n';
    } catch (const std::exception& error) {
        std::cerr<<"P111_RESIDENT_UPLOAD_UNIT FAIL "<<error.what()<<'\n';
        return 1;
    }
    return 0;
}

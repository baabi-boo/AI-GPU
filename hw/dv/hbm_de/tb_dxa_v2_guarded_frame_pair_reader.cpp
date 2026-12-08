// SPDX-License-Identifier: Apache-2.0
//
// Unit boundary only. The exact leaf sees explicit registered guard-client
// responses. Nothing here implements stock, RS ECC, a PHY, or DRAM timing.
#include "VVX_dxa_v2_guarded_frame_pair_reader.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {
using Beat = std::array<uint32_t,16>;
constexpr unsigned read_op=0, write_op=1;
constexpr unsigned ok=0, bad_span=1, media=2, transport=3;
constexpr uint64_t lower70=0xffffffffff000000ULL, upper70=0x000000003fffffffULL;

struct Frame {
    unsigned slot;
    uint32_t source, group, base, first;
    unsigned bytes;
    uint32_t end() const { return base+128u; }
    uint32_t beat(unsigned half) const { return (base>>6)+half; }
};

struct Debt { uint32_t beat; unsigned tag; };
constexpr Frame b{1,0x20,0x100,0x3080,0x3098,70};
constexpr Frame a{0,0x10,0x101,0x3000,0x303d,4};
constexpr Frame edge{0,0x31,0x102,0x7fffff80u,0x7ffffff8u,8};
constexpr Frame crossing_limit{1,0x44,0x103,0x7fffff80u,0x7ffffff8u,9};

Beat pattern(uint32_t salt) {
    Beat r{};
    for (unsigned i=0; i<r.size(); ++i)
        r[i]=(salt+0x01000193u*i)^(0x87a6171bu>>(i%19));
    return r;
}
Beat masked(const Beat& data,uint64_t strobe) {
    Beat r{};
    for (unsigned i=0; i<64; ++i)
        if ((strobe>>i)&1u)
            r[i/4u]|=data[i/4u]&(uint32_t{0xff}<<(8u*(i%4u)));
    return r;
}
template <typename Wide>
void drive(Wide& pin,const Beat& data) {
    for (unsigned i=0; i<data.size(); ++i)
        pin[i]=data[i];
}
template <typename Wide>
Beat sample(const Wide& pin) {
    Beat data{};
    for (unsigned i=0; i<data.size(); ++i)
        data[i]=pin[i];
    return data;
}

struct Counts {
    unsigned commands=0, issues=0, replies=0, outputs=0, receipts=0;
};

struct Test {
    VerilatedContext context;
    VVX_dxa_v2_guarded_frame_pair_reader d{&context};
    unsigned checks=0, cycles=0, cases=0;
    Counts n;
    std::string phase;

    void need(bool yes,const char* why) {
        ++checks;
        if (!yes)
            throw std::runtime_error(phase+" cycle "+std::to_string(cycles)+
                                     " check "+std::to_string(checks)+": "+why);
    }

    void step() {
        d.clk=0;
        d.eval();
        if (!d.reset) {
            n.commands+=unsigned(d.cmd_valid&&d.cmd_ready);
            n.issues+=unsigned(d.guard_req_valid&&d.guard_req_ready);
            n.replies+=unsigned(d.guard_rsp_valid&&d.guard_rsp_ready);
            n.outputs+=unsigned(d.out_valid&&d.out_ready);
            n.receipts+=unsigned(d.rsp_valid&&d.rsp_ready);
        }
        context.timeInc(1);
        d.clk=1;
        d.eval();
        context.timeInc(1);
        d.clk=0;
        d.eval();
        ++cycles;
    }

    template <class Fn>
    void until(Fn ready,const char* why) {
        d.eval();
        for (unsigned i=0; i<40&&!ready(); ++i)
            step();
        need(ready(),why);
    }

    void reset(const char* name) {
        ++cases;
        phase=name;
        d.reset=1;
        d.media_open=0;
        d.scope_lease_active=0;
        d.scope_transport_fault=0;
        d.scope_slot=0;
        d.scope_source_epoch=0;
        d.scope_group_epoch=0;
        d.scope_source_base=0;
        d.scope_source_end=0;
        d.cmd_valid=0;
        d.cmd_frame_base=0;
        d.cmd_frame_bytes=0;
        d.out_ready=0;
        d.rsp_ready=0;
        d.guard_req_ready=0;
        d.guard_rsp_valid=0;
        d.guard_rsp_op=read_op;
        d.guard_rsp_tag=0;
        drive(d.guard_rsp_data,Beat{});
        d.guard_rsp_corrected=0;
        d.guard_rsp_error=0;
        step();
        step();
        d.reset=0;
        d.eval();
        need(!d.active&&!d.parked&&!d.protocol_fault&&!d.owed_mask&&!d.cmd_ready&&
             !d.guard_req_valid&&!d.guard_rsp_ready&&!d.out_valid&&!d.rsp_valid,
             "reset left a command/data/credit path open before mount and owner");
    }

    void present(const Frame& f) {
        d.scope_slot=f.slot;
        d.scope_source_epoch=f.source;
        d.scope_group_epoch=f.group;
        d.scope_source_base=f.base;
        d.scope_source_end=f.end();
        d.cmd_frame_base=f.first;
        d.cmd_frame_bytes=f.bytes;
        d.cmd_valid=1;
        d.eval();
    }

    void take_frame() {
        d.eval();
        need(d.cmd_valid&&d.cmd_ready&&!d.active&&!d.owed_mask&&
             !d.guard_req_valid&&!d.out_valid&&!d.rsp_valid,
             "new frame was not jointly ready in the healthy sole-owner boundary");
        const auto before=n.commands;
        step();
        d.cmd_valid=0;
        d.eval();
        need(n.commands==before+1&&d.active&&!d.cmd_ready&&!d.owed_mask&&
             !d.guard_req_valid&&!d.out_valid,
             "command was not booked exactly once or borrowed a preexisting request");
    }

    void start(const Frame& f) {
        d.media_open=1;
        d.scope_lease_active=1;
        present(f);
        take_frame();
    }

    Debt probe_offer(uint32_t addr) {
        until([&]{return d.guard_req_valid;},"expected genuine outstanding guard offer");
        need(d.guard_req_beat==addr&&d.guard_req_op==read_op&&!d.guard_req_strobe&&
             sample(d.guard_req_data)==Beat{},"guard offer was not an exact canonical full-beat READ");
        return {d.guard_req_beat,d.guard_req_tag};
    }

    Debt take_issue(uint32_t addr) {
        const auto expected=probe_offer(addr);
        const auto before=n.issues;
        d.guard_req_ready=1;
        step();
        d.guard_req_ready=0;
        d.eval();
        need(n.issues==before+1,"expected one actual offered guard acceptance");
        return expected;
    }

    void show_reply(const Debt& debt,const Beat& data,bool corrected=false,
                    bool error=false,unsigned op=read_op) {
        d.guard_rsp_valid=1;
        d.guard_rsp_op=op;
        d.guard_rsp_tag=debt.tag;
        drive(d.guard_rsp_data,data);
        d.guard_rsp_corrected=corrected;
        d.guard_rsp_error=error;
        d.eval();
    }

    void take_reply(const Debt& debt,const Beat& data,bool corrected=false,bool error=false) {
        show_reply(debt,data,corrected,error);
        need(d.guard_rsp_ready,"matching registered old guard terminal was not accepted");
        const auto before=n.replies;
        step();
        d.guard_rsp_valid=0;
        d.eval();
        need(n.replies==before+1,"real boundary return did not earn exactly one payment");
    }

    void quiet(unsigned ticks,unsigned outstanding) {
        for (unsigned i=0; i<ticks; ++i) {
            need(d.active&&d.owed_mask==outstanding&&!d.guard_req_valid&&!d.out_valid&&!d.rsp_valid,
                 "manufactured output/new issue/receipt while missing an older owned return");
            step();
        }
    }

    void out_is(uint32_t addr,const Beat& data,uint64_t strobe,bool corrected,bool last) {
        need(d.out_valid&&d.out_beat==addr&&d.out_strobe==strobe&&
             sample(d.out_data)==masked(data,strobe)&&bool(d.out_corrected)==corrected&&
             bool(d.out_last)==last&&!d.rsp_valid,
             "output payload/shape/order/LAST did not match the actual accepted frame bytes");
    }

    void wait_out(uint32_t addr,const Beat& data,uint64_t strobe,bool corrected,bool last) {
        until([&]{return d.out_valid;},"expected authorized address-ordered output");
        out_is(addr,data,strobe,corrected,last);
    }

    void hold_out(uint32_t addr,const Beat& data,uint64_t strobe,bool corrected,bool last,unsigned ticks) {
        for (unsigned i=0; i<ticks; ++i) {
            out_is(addr,data,strobe,corrected,last);
            step();
        }
        out_is(addr,data,strobe,corrected,last);
    }

    void take_output() {
        const auto before=n.outputs;
        d.out_ready=1;
        step();
        d.out_ready=0;
        d.eval();
        need(n.outputs==before+1&&!d.out_valid,"one stream credit must spend only one held beat");
    }

    void receipt_is(const Frame& f,unsigned status,unsigned prefix,unsigned issued,
                    unsigned paid,unsigned corrections) {
        need(d.rsp_valid&&d.rsp_status==status&&d.rsp_slot==f.slot&&d.rsp_source_epoch==f.source&&
             d.rsp_group_epoch==f.group&&d.rsp_source_base==f.base&&d.rsp_source_end==f.end()&&
             d.rsp_frame_base==f.first&&d.rsp_frame_bytes==f.bytes&&d.rsp_prefix_bytes==prefix&&
             d.rsp_issued_mask==issued&&d.rsp_paid_mask==paid&&d.rsp_corrected_mask==corrections&&
             d.active&&!d.cmd_ready&&!d.owed_mask&&!d.guard_req_valid&&!d.out_valid,
             "terminal did not hold exact owner, paid-debt evidence and accepted prefix");
    }

    void receipt(const Frame& f,unsigned status,unsigned prefix,unsigned issued,
                 unsigned paid,unsigned corrections) {
        until([&]{return d.rsp_valid;},"expected fully drained held original terminal");
        for (unsigned i=0;i<4;++i) {
            receipt_is(f,status,prefix,issued,paid,corrections);
            step();
        }
        receipt_is(f,status,prefix,issued,paid,corrections);
        const auto before=n.receipts;
        d.rsp_ready=1;
        step();
        d.rsp_ready=0;
        d.eval();
        need(n.receipts==before+1&&!d.active&&!d.rsp_valid&&!d.out_valid&&!d.guard_req_valid&&
             bool(d.parked)==(status==media||status==transport),
             "terminal acceptance did not retire healthy frame or park failed frame");
    }

    void healthy_frames() {
        reset("cold, older physical result owed and younger arrives first");
        present(b);
        for (unsigned i=0;i<3;++i) {
            need(d.cmd_valid&&!d.cmd_ready&&!d.guard_req_valid&&!d.rsp_valid&&!d.protocol_fault,
                 "cold frame gained authority before media mount");
            step();
        }
        d.media_open=1;
        for (unsigned i=0;i<3;++i) {
            d.eval();
            need(d.cmd_valid&&!d.cmd_ready&&!d.guard_req_valid&&!d.rsp_valid,
                 "mount alone borrowed a source lease");
            step();
        }
        d.scope_lease_active=1;
        take_frame();

        const auto low=take_issue(b.beat(0));
        const auto high=take_issue(b.beat(1));
        need(low.tag!=high.tag&&d.owed_mask==3,"two distinct same-port debts never coexisted");
        const auto x=pattern(0x1905eed), y=pattern(0x337ca1f);
        take_reply(high,y);
        quiet(5,1);
        take_reply(low,x);
        wait_out(low.beat,x,lower70,false,false);
        hold_out(low.beat,x,lower70,false,false,4);
        take_output();
        wait_out(high.beat,y,upper70,false,true);
        hold_out(high.beat,y,upper70,false,true,3);
        take_output();
        receipt(b,ok,70,3,3,0);
        need(n.commands==1&&n.issues==2&&n.replies==2&&n.outputs==2&&n.receipts==1&&!d.protocol_fault,
             "positive frame lost original boundary accounting");

        phase="newer group accepts different source epoch and corrected final while older output held";
        start(a);
        const auto lo2=take_issue(a.beat(0));
        const auto hi2=take_issue(a.beat(1));
        need(lo2.tag!=hi2.tag&&d.owed_mask==3,"next exact scope did not reserve two distinct same-port debts");
        const auto v=pattern(0x887711dd), w=pattern(0x20f19);
        take_reply(lo2,v);
        wait_out(lo2.beat,v,0xe000000000000000ULL,false,false);
        hold_out(lo2.beat,v,0xe000000000000000ULL,false,false,3);
        take_reply(hi2,w,true);
        need(d.owed_mask==0&&!d.protocol_fault,
             "a younger usable guard return depended on paying held older output");
        hold_out(lo2.beat,v,0xe000000000000000ULL,false,false,3);
        take_output();
        wait_out(hi2.beat,w,1,true,true);
        hold_out(hi2.beat,w,1,true,true,3);
        take_output();
        receipt(a,ok,4,3,3,2);

        phase="exclusive top of low half: only upper is touched";
        start(edge);
        const auto top=take_issue(0x1ffffffu);
        need(d.owed_mask==2,"upper-only accepted plan borrowed lower debt");
        take_reply(top,w);
        wait_out(top.beat,w,0xff00000000000000ULL,false,true);
        take_output();
        receipt(edge,ok,8,2,2,0);

        phase="one byte past high exclusive limit is a zero-payment accepted BAD_SPAN";
        start(crossing_limit);
        receipt(crossing_limit,bad_span,0,0,0,0);
        need(n.commands==4&&n.issues==5&&n.replies==5&&n.outputs==5&&n.receipts==4&&!d.protocol_fault,
             "bad span reached media or qualified a nonexistent stream");
    }

    void media_prefix(bool upper_first_failure) {
        reset(upper_first_failure ? "younger media error retains older payable prefix"
                                  : "older media error waits for younger debt and never outputs it");
        const auto before=n;
        start(b);
        const auto lo=take_issue(b.beat(0));
        const auto hi=take_issue(b.beat(1));
        need(d.owed_mask==3&&lo.tag!=hi.tag,"real matching failure test needs both outstanding debts");
        const auto x=pattern(0x155e21);
        if (upper_first_failure) {
            take_reply(hi,Beat{},false,true);
            quiet(4,1);
            take_reply(lo,x,true);
            wait_out(lo.beat,x,lower70,true,false);
            hold_out(lo.beat,x,lower70,true,false,3);
            take_output();
            receipt(b,media,40,3,3,1);
        } else {
            take_reply(lo,Beat{},false,true);
            quiet(6,2);
            take_reply(hi,x);
            receipt(b,media,0,3,3,0);
        }
        need(!d.protocol_fault&&n.commands==before.commands+1&&n.issues==before.issues+2&&
             n.replies==before.replies+2&&n.outputs==before.outputs+unsigned(upper_first_failure)&&
             n.receipts==before.receipts+1,
             "canonical media failure was confused with transport or younger output credit");
    }

    void active_live_fault(bool already_offered_upper) {
        reset(already_offered_upper ? "live fault cannot withdraw a held upper guard offer"
                                    : "live fault stops fresh upper offer while true lower already owes");
        const auto before=n;
        start(b);
        const auto lo=take_issue(b.beat(0));
        Debt hi{};
        if (already_offered_upper)
            hi=probe_offer(b.beat(1));
        else
            need(!d.guard_req_valid,"setup left upper already exposed before the independent stop");
        d.scope_transport_fault=1;
        d.eval();
        need(d.protocol_fault&&d.guard_req_valid==already_offered_upper&&d.owed_mask==1,
             "same-edge scope fault failed to distinguish prior offer from fresh issue");
        if (already_offered_upper) {
            for (unsigned i=0;i<4;++i) {
                need(d.guard_req_valid&&d.guard_req_beat==hi.beat&&d.guard_req_tag==hi.tag&&
                     d.guard_req_op==read_op&&!d.guard_req_strobe&&sample(d.guard_req_data)==Beat{},
                     "scope fault changed an exposed old guard tuple");
                step();
            }
            take_reply(lo,pattern(0xa271));
            need(!d.out_valid&&!d.rsp_valid&&d.guard_req_valid&&d.owed_mask==0,
                 "first legal return bypassed earlier exposed unpaid upper guard offer");
            const auto accepted=take_issue(hi.beat);
            need(accepted.tag==hi.tag&&d.owed_mask==2,"old upper guard tag changed on its real acceptance");
            take_reply(accepted,pattern(0x1770));
            receipt(b,transport,0,3,3,0);
        } else {
            quiet(5,1);
            take_reply(lo,pattern(0xa271));
            receipt(b,transport,0,1,1,0);
        }
        const unsigned expected=already_offered_upper ? 2 : 1;
        need(d.protocol_fault&&n.issues==before.issues+expected&&n.replies==before.replies+expected&&
             n.outputs==before.outputs&&n.receipts==before.receipts+1,
             "live fault did not permit only real older debt to drain before transport terminal");
    }

    void late_live_fault() {
        reset("late scope fault cannot withdraw already offered final output");
        const auto before=n;
        start(edge);
        const auto old=take_issue(edge.beat(1));
        const auto data=pattern(0x765ae482);
        take_reply(old,data,true);
        wait_out(old.beat,data,0xff00000000000000ULL,true,true);
        d.scope_transport_fault=1;
        d.eval();
        need(d.protocol_fault,"late independently observed scope fault was not visible before acceptance");
        hold_out(old.beat,data,0xff00000000000000ULL,true,true,5);
        take_output();
        receipt(edge,transport,8,2,2,2);
        need(n.issues==before.issues+1&&n.replies==before.replies+1&&n.outputs==before.outputs+1,
             "an irrevocable old output was erased or paid twice at the late-fault boundary");
    }

    void stale_group() {
        reset("accepted BAD_SPAN spends its full group; same old group offer remains refused");
        const auto before=n;
        start(crossing_limit);
        receipt(crossing_limit,bad_span,0,0,0,0);
        Frame attempted=edge;
        attempted.group=crossing_limit.group;
        attempted.source=crossing_limit.source+1;
        present(attempted);
        for (unsigned i=0;i<10;++i) {
            need(d.cmd_valid&&!d.cmd_ready&&!d.active&&!d.parked&&!d.protocol_fault&&
                 !d.guard_req_valid&&!d.out_valid&&!d.rsp_valid,
                 "backpressured stale group became a command or created false receipt");
            step();
        }
        need(n.commands==before.commands+1&&n.issues==before.issues&&n.replies==before.replies&&
             n.outputs==before.outputs&&n.receipts==before.receipts+1,
             "stale group was taken instead of retaining valid/ready refusal");
        // Deliberately end with the identical original cmd still offered.
    }

    void early_head() {
        reset("held early shape-identical echo cannot acquire ownership after old guard take");
        const auto before=n;
        start(b);
        const auto held=probe_offer(b.beat(0));
        show_reply(held,pattern(0x444521));
        need(d.protocol_fault&&!d.guard_rsp_ready&&!d.owed_mask,
             "unowed valid response earned authority before the actual old guard handshake");
        for (unsigned i=0;i<3;++i) {
            need(d.guard_req_valid&&d.guard_req_beat==held.beat&&d.guard_req_tag==held.tag&&
                 d.guard_rsp_valid&&!d.guard_rsp_ready&&!d.out_valid&&!d.rsp_valid,
                 "first live fault retracted old request or accepted the forged returned head");
            step();
        }
        const auto paid_offer=take_issue(held.beat);
        need(paid_offer.tag==held.tag&&d.owed_mask==1&&d.parked,
             "the old request did not become a real debt while early head stayed quarantined");
        for (unsigned i=0;i<8;++i) {
            need(d.guard_rsp_valid&&!d.guard_rsp_ready&&d.active&&d.owed_mask==1&&d.protocol_fault&&
                 !d.guard_req_valid&&!d.out_valid&&!d.rsp_valid,
                 "same held early echo was later upgraded to the original return");
            step();
        }
        need(n.issues==before.issues+1&&n.replies==before.replies&&n.outputs==before.outputs&&
             n.receipts==before.receipts,"refused lower head spent debt or manufactured a terminal");
    }

    void bad_return(unsigned kind) {
        reset(kind==0 ? "wrong-direction held return" : kind==1 ? "unknown-tag held return"
                                                              : "noncanonical media held return");
        const auto before=n;
        start(b);
        const auto lo=take_issue(b.beat(0));
        Debt offered=lo;
        if (kind==1)
            offered.tag^=0x80;
        show_reply(offered,pattern(0xa9d761u),false,kind==2,kind==0 ? write_op : read_op);
        need(!d.guard_rsp_ready&&d.protocol_fault&&d.owed_mask==1,
             "foreign or noncanonical head spent an accepted but different READ");
        for (unsigned i=0;i<6;++i) {
            need(d.guard_rsp_valid&&!d.guard_rsp_ready&&d.active&&d.owed_mask==1&&
                 !d.guard_req_valid&&!d.out_valid&&!d.rsp_valid,
                 "bad return offered new media or falsely drained the actual owner");
            step();
        }
        need(d.parked&&n.issues==before.issues+1&&n.replies==before.replies&&
             n.outputs==before.outputs&&n.receipts==before.receipts,
             "quarantine failed to retain original debt without a synthetic terminal");
    }
};
} // namespace

int main(int argc,char** argv) {
    try {
        if (argc>2)
            throw std::runtime_error("usage: [--early-held-head|--bad-heads|--stale-group]");
        const std::string mode=argc==2 ? argv[1] : "normal";
        Test t;
        t.context.commandArgs(argc,argv);
        t.context.assertOn(true);
        if (mode=="normal") {
            t.healthy_frames();
            t.media_prefix(true);
            t.media_prefix(false);
            t.active_live_fault(false);
            t.active_live_fault(true);
            t.late_live_fault();
        } else if (mode=="--early-held-head") {
            t.early_head();
        } else if (mode=="--bad-heads") {
            for (unsigned kind=0;kind<3;++kind)
                t.bad_return(kind);
        } else if (mode=="--stale-group") {
            t.stale_group();
        } else {
            throw std::runtime_error("unknown frame-reader unit mode "+mode);
        }
        t.d.final();
        std::cout<<"P110_FRAME_PAIR_UNIT PASS checks="<<t.checks<<" cycles="<<t.cycles
                 <<" cases="<<t.cases<<" commands="<<t.n.commands<<" issues="<<t.n.issues
                 <<" replies="<<t.n.replies<<" outputs="<<t.n.outputs<<" receipts="<<t.n.receipts<<'\n';
    } catch (const std::exception& error) {
        std::cerr<<"P110_FRAME_PAIR_UNIT FAIL "<<error.what()<<'\n';
        return 1;
    }
    return 0;
}

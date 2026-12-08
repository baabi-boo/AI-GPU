// SPDX-License-Identifier: Apache-2.0
//
// Independent asserted P124 owner boundary. This test drives the prior
// retirement payment, custody and modeled guard pins only. It does not
// instantiate P123, any memory hierarchy, a lower guard, or a PHY.
#include "VVX_dxa_failed_source_zero_maintenance_owner.h"

#include <array>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <string_view>

namespace {

constexpr unsigned read_op=0, write_op=1;
enum Status : unsigned {
    ok=0, bad_command=1, unsafe=2, write_error=3, read_error=4, read_mismatch=5,
    protocol=6, read_corrected=7
};

using Data=std::array<std::uint32_t,16>;
constexpr Data zeros{};
constexpr std::uint64_t full_strobe=~std::uint64_t{0};

struct Key {
    std::uint32_t slot, source, group, base, end;
    bool operator==(const Key& x) const {
        return slot==x.slot && source==x.source && group==x.group && base==x.base && end==x.end;
    }
};
struct Audit { unsigned live, qualified, revoked; std::uint64_t epoch; };
struct Prior { Key key; unsigned before, after, status; };

constexpr Key a{0,0x812034efu,0x6951f059u,0x0003e200u,0x0003e280u};
constexpr Key b{1,0xda2234efu,0xe4135529u,0x7fffff80u,0x80000000u};
// Exact selected epoch in its own word; equal low tag-generating bits
// cannot make the other role/source/group the current retained owner.
constexpr Audit after_a{3,0,3,0xbe9904ef812034efull};
constexpr Audit after_b{3,1,2,0xda2234ef812034efull};
constexpr std::uint32_t parent_tag=0xe8fcb189u;

struct Request {
    unsigned op, beat, tag;
    Data data;
    std::uint64_t strobe;
    bool operator==(const Request& x) const {
        return op==x.op && beat==x.beat && tag==x.tag && data==x.data && strobe==x.strobe;
    }
};
struct Reply {
    unsigned op, tag;
    bool corrected, error;
    Data data;
    bool operator==(const Reply& x) const {
        return op==x.op && tag==x.tag && corrected==x.corrected && error==x.error && data==x.data;
    }
};
struct Progress {
    unsigned wi=0, wp=0, wc=0, ri=0, rp=0, verified=0;
    bool operator==(const Progress& x) const {
        return wi==x.wi && wp==x.wp && wc==x.wc && ri==x.ri && rp==x.rp && verified==x.verified;
    }
};
struct Receipt {
    std::uint32_t tag;
    Key key;
    Status status;
    Progress progress;
    bool operator==(const Receipt& x) const {
        return tag==x.tag && key==x.key && status==x.status && progress==x.progress;
    }
};

struct Totals {
    unsigned cases=0, cycles=0, checks=0, prior_pulses=0, commands=0, issued=0, paid=0, writes=0, verified=0;
    unsigned receipts=0, request_held=0, result_held=0, statuses=0;
    void tally(const Totals& x) {
        cases+=x.cases; cycles+=x.cycles; checks+=x.checks; prior_pulses+=x.prior_pulses;
        commands+=x.commands; issued+=x.issued; paid+=x.paid; writes+=x.writes;
        verified+=x.verified; receipts+=x.receipts; request_held+=x.request_held;
        result_held+=x.result_held; statuses|=x.statuses;
    }
};

struct Edge { bool host, req, rsp, receipt; };

VerilatedContext* setup(VerilatedContext& c) {
    c.threads(1);
    c.assertOn(true);
    return &c;
}

class Bench {
    VerilatedContext c_;
    bool hold_req_=false, hold_return_=false;
    Request held_req_{};
    Receipt held_return_{};
    Key command_{};
    std::uint32_t command_id_=0;
    unsigned issue_cycle_=0, last_paid_cycle_=0;
    Progress traffic_{};

public:
    VVX_dxa_failed_source_zero_maintenance_owner d{setup(c_)};
    Totals n;
    const Key owner;
    const Audit audit;
    const std::string_view label;

    Bench(Key x, Audit raw, std::string_view why) : owner(x), audit(raw), label(why) {
        n.cases=1;
        d.clk=0; d.reset=1;
        d.revoke_result_paid=0; drive_prior({Key{},0,0,0});
        d.scope_live=0; drive_scope(Key{});
        d.snapshot_disposed=0; d.snapshot_valid_mask=0;
        drive_audit(Audit{}); d.issue_safe=0; d.execution_safe=0; d.transport_fault=0;
        d.cmd_valid=0; drive_cmd(Key{},0);
        d.guard_req_ready=0; d.guard_rsp_valid=0; drive_rsp(Reply{});
        d.result_ready=0;
        tick(); tick();
        d.reset=0;
        d.scope_live=1; drive_scope(owner);
        d.snapshot_disposed=1; d.snapshot_valid_mask=0;
        drive_audit(audit);
        d.issue_safe=1; d.execution_safe=1;
        quiet();
        need(!d.busy && !d.parked && !d.protocol_fault && !d.cmd_ready,"expected cold owner state");
    }

    ~Bench() { d.final(); }

    void need(bool yes, std::string_view why) {
        ++n.checks;
        if (!yes)
            throw std::runtime_error(std::string(label)+" cycle "+std::to_string(n.cycles)+": "+std::string(why));
    }

    void settle() { d.eval(); }

    void drive_scope(Key x) {
        d.scope_slot=x.slot; d.scope_source_epoch=x.source; d.scope_group_epoch=x.group;
        d.scope_source_base=x.base; d.scope_source_end=x.end;
    }

    void drive_audit(Audit x) {
        d.audit_record_live=x.live; d.audit_qualified=x.qualified;
        d.audit_revoked=x.revoked; d.audit_record_epoch=x.epoch;
    }

    void drive_prior(Prior x) {
        d.revoke_result_slot=x.key.slot; d.revoke_result_source_epoch=x.key.source;
        d.revoke_result_group_epoch=x.key.group; d.revoke_result_source_base=x.key.base;
        d.revoke_result_source_end=x.key.end; d.revoke_result_before_mask=x.before;
        d.revoke_result_after_mask=x.after; d.revoke_result_status=x.status;
    }

    void drive_cmd(Key x,std::uint32_t tag) {
        d.cmd_slot=x.slot; d.cmd_source_epoch=x.source; d.cmd_group_epoch=x.group;
        d.cmd_source_base=x.base; d.cmd_source_end=x.end; d.cmd_tag=tag;
    }

    void drive_rsp(const Reply& x) {
        d.guard_rsp_op=x.op; d.guard_rsp_tag=x.tag;
        d.guard_rsp_corrected=x.corrected; d.guard_rsp_error=x.error;
        for (unsigned w=0;w<x.data.size();++w) d.guard_rsp_data[w]=x.data[w];
    }

    Prior proved() const { return {owner,audit.qualified | (1u << owner.slot),audit.qualified,0}; }

    Request expected_request(unsigned k) const {
        return {k<2?write_op:read_op, (owner.base>>6)+(k&1u), ((owner.source<<2)|k)&255u,
                zeros, k<2?full_strobe:0};
    }

    Reply expected_response(unsigned k, bool error=false, bool corrected=false, Data data={}) const {
        const auto request=expected_request(k);
        return {request.op,request.tag,corrected,error,data};
    }

    Request request() const {
        Request r{d.guard_req_op,d.guard_req_beat,d.guard_req_tag,{},d.guard_req_strobe};
        for (unsigned w=0;w<r.data.size();++w) r.data[w]=d.guard_req_data[w];
        return r;
    }
    Reply response() const {
        Reply r{d.guard_rsp_op,d.guard_rsp_tag,d.guard_rsp_corrected!=0,d.guard_rsp_error!=0,{}};
        for (unsigned w=0;w<r.data.size();++w) r.data[w]=d.guard_rsp_data[w];
        return r;
    }
    Receipt result() const {
        return {d.result_tag,{d.result_slot,d.result_source_epoch,d.result_group_epoch,
                 d.result_source_base,d.result_source_end},static_cast<Status>(d.result_status),
                {d.result_write_issued_mask,d.result_write_paid_mask,d.result_write_confirmed_mask,
                 d.result_read_issued_mask,d.result_read_paid_mask,d.result_verified_mask}};
    }

    Edge tick() {
        settle();
        const bool request_valid=d.guard_req_valid, result_valid=d.result_valid;
        const Edge e{bool(d.cmd_valid && d.cmd_ready), request_valid && d.guard_req_ready,
                     bool(d.guard_rsp_valid && d.guard_rsp_ready), result_valid && d.result_ready};
        if (!d.reset) {
            need(!hold_req_ || (request_valid && request()==held_req_),"irrevocable old guard offer was changed or withdrawn");
            need(!hold_return_ || (result_valid && result()==held_return_),"prior held host result was changed or withdrawn");
            need(!d.guard_rsp_ready || d.guard_rsp_valid,"absent lower VALID asserted READY");
            need(!request_valid || (n.commands==1 && n.issued==n.paid && n.issued<4 && !result_valid
                   && request()==expected_request(n.issued)),"guard offer was not exact selected canonical ordinal");
            if (e.host) {
                need(n.prior_pulses==1 && !d.revoke_result_paid && n.commands==0 && !e.req && !e.rsp && !result_valid,
                     "host command was not accepted after earlier separate revoke payment");
                command_={d.cmd_slot,d.cmd_source_epoch,d.cmd_group_epoch,d.cmd_source_base,d.cmd_source_end};
                command_id_=d.cmd_tag;
            }
            if (e.req) {
                need(!e.rsp && !e.host && !e.receipt && n.issued==n.paid,"new work overtook accepted guard debt");
                const unsigned bit=1u<<(n.issued&1u);
                if (n.issued<2) traffic_.wi|=bit;
                else traffic_.ri|=bit;
                issue_cycle_=n.cycles;
            }
            if (e.rsp) {
                const auto x=response();
                const auto owed=expected_request(n.paid);
                need(n.paid<4 && n.issued==n.paid+1 && n.cycles>issue_cycle_ && !result_valid && !e.req
                     && x.op==owed.op && x.tag==owed.tag
                     && (!(x.op==write_op || x.error) || (!x.corrected && x.data==zeros)),
                     "lower READY spent an early, foreign, malformed or non-owned response");
                const unsigned bit=1u<<(n.paid&1u);
                if (x.op==write_op) {
                    traffic_.wp|=bit;
                    if (!x.error) { traffic_.wc|=bit; ++n.writes; }
                } else {
                    traffic_.rp|=bit;
                    if (!x.error && !x.corrected && x.data==zeros) { traffic_.verified|=bit; ++n.verified; }
                }
                last_paid_cycle_=n.cycles;
            }
            if (result_valid) {
                const auto x=result();
                need(n.commands==1 && n.issued==n.paid && n.receipts==0 && x.tag==command_id_
                     && x.key==command_ && x.progress==traffic_ && !request_valid && !e.rsp,
                     "host receipt did not preserve actual command and paid operation accounting");
                if (x.status==ok)
                    need(n.paid==4 && traffic_==Progress{3,3,3,3,3,3} && n.cycles>last_paid_cycle_+1u,
                         "a last guard pay was published as success without a later debt-free recheck");
                if (e.receipt) n.statuses|=1u<<x.status;
            }
            hold_req_=request_valid && !d.guard_req_ready;
            if (hold_req_) held_req_=request();
            hold_return_=result_valid && !d.result_ready;
            if (hold_return_) held_return_=result();
            n.prior_pulses+=unsigned(d.revoke_result_paid!=0);
            n.commands+=unsigned(e.host); n.issued+=unsigned(e.req); n.paid+=unsigned(e.rsp);
            n.receipts+=unsigned(e.receipt);
            n.request_held+=unsigned(hold_req_); n.result_held+=unsigned(hold_return_);
        }
        c_.timeInc(1); d.clk=1; d.eval();
        c_.timeInc(1); d.clk=0; d.eval();
        ++n.cycles;
        return e;
    }

    void quiet() {
        settle();
        need(!d.guard_req_valid && !d.guard_rsp_ready && !d.result_valid,
             "unexpected guard request/ACK or premature outward result");
    }

    void prior(Prior p) {
        drive_prior(p);
        d.revoke_result_paid=1;
        const auto e=tick();
        need(!e.host && !e.req && !e.rsp && !e.receipt,"earlier revocation and current command/pay were conflated");
        d.revoke_result_paid=0;
    }

    void take_cmd(Key x,std::uint32_t tag=parent_tag) {
        drive_cmd(x,tag);
        d.cmd_valid=1;
        settle();
        need(d.cmd_ready && !d.guard_req_valid && !d.result_valid,"prequalified host command did not have its own edge");
        const auto e=tick();
        d.cmd_valid=0;
        need(e.host && !e.req && !e.rsp && !e.receipt && n.commands==1,"original host command was not accepted once");
    }

    void begin() {
        prior(proved());
        take_cmd(owner);
    }

    void offered(unsigned k) {
        settle();
        need(d.guard_req_valid && request()==expected_request(k) && !d.guard_rsp_ready && !d.result_valid,
             "actual guard offer did not have exact zero/strobe/address/op/tag");
    }

    void reveal(unsigned k) {
        d.guard_req_ready=0;
        quiet();
        tick();
        offered(k);
    }

    void issue(unsigned k) {
        d.guard_req_ready=1;
        offered(k);
        const auto e=tick();
        d.guard_req_ready=0;
        quiet();
        need(e.req && !e.rsp && !e.receipt && n.issued==k+1,"exact request never became accepted debt");
    }

    void pay(unsigned k, Reply reply) {
        drive_rsp(reply);
        d.guard_rsp_valid=1;
        settle();
        need(d.guard_rsp_ready && !d.guard_req_valid && !d.result_valid,
             "exact authentic later guard debt could not drain independently of fresh work");
        const auto e=tick();
        d.guard_rsp_valid=0;
        settle();
        need(e.rsp && !e.req && !e.receipt && n.paid==k+1,"actual matching old return not paid once");
    }

    void step_operation(unsigned k) {
        reveal(k);
        issue(k);
        pay(k,expected_response(k));
    }

    void verify_receipt(Status status, Progress expect) {
        settle();
        need(d.result_valid && result()==Receipt{command_id_,command_,status,expect} && traffic_==expect,
             "wrong canonical status or updated progress");
    }

    void receive(Status status, Progress expected) {
        verify_receipt(status,expected);
        d.result_ready=1;
        const auto e=tick();
        d.result_ready=0;
        quiet();
        need(e.receipt && n.receipts==1 && !d.busy && !d.cmd_ready,"exact held receipt not paid once");
    }
};

constexpr Progress none{};
constexpr Progress w0{1,1,1,0,0,0};
constexpr Progress all{3,3,3,3,3,3};

void positive(Totals& all_modes,Key key,Audit audit,std::string_view label) {
    Bench h(key,audit,label);
    h.drive_prior(h.proved()); // Exact words without the earlier paid pulse.
    h.drive_cmd(key,parent_tag);
    h.d.cmd_valid=1; h.d.guard_req_ready=1;
    for (unsigned k=0;k<3;++k) {
        h.tick(); h.quiet();
        h.need(!h.d.cmd_ready && !h.d.busy && !h.d.parked,"naked P123 payload bought host command");
    }
    h.prior(h.proved());
    h.d.issue_safe=0; // receipt may admit; guarded issue must wait byte-for-byte
    h.take_cmd(key);
    for (unsigned k=0;k<4;++k) {
        for (unsigned wait=0;wait<3;++wait) {
            h.tick(); h.quiet();
            h.need(h.d.busy && !h.d.parked && !h.d.protocol_fault && h.n.issued==k,
                   "temporary arbitration denial consumed phase or minted unsafe");
        }
        h.d.issue_safe=1;
        h.reveal(k);
        for (unsigned wait=0;wait<4;++wait) {
            h.tick(); h.offered(k);
            h.need(h.n.issued==k,"request READY-low spent the lower phase");
        }
        h.issue(k);
        h.d.issue_safe=0; // not an active safety failure; existing debt must still pay
        h.tick(); h.quiet();
        if (k==3) h.d.result_ready=1;
        h.pay(k,h.expected_response(k));
        h.quiet();
    }
    h.d.result_ready=0;
    for (unsigned wait=0;wait<5;++wait) {
        h.tick(); h.quiet();
        h.need(h.d.busy && !h.d.parked && h.n.paid==4 && h.n.receipts==0,
               "temporary final arbitration wait produced host success or failure");
    }
    h.d.issue_safe=1;
    h.quiet(); // Current level alone, without the new edge, cannot publish.
    h.tick();
    for (unsigned wait=0;wait<7;++wait) {
        h.verify_receipt(ok,all);
        h.tick();
    }
    h.receive(ok,all);
    h.prior(h.proved());
    h.quiet();
    h.need(!h.d.busy && h.d.parked && h.d.protocol_fault && h.n.commands==1 && h.n.receipts==1 && h.n.paid==4,
           "same paid P123 record re-opened a spent context");
    all_modes.tally(h.n);
}

void authorization(Totals& t) {
    const char* false_proofs[]={"foreign paid revoke slot","foreign paid revoke group",
        "wrong old qualified mask","wrong paid after mask","non-successful P123 terminal","unretained snapshot",
        "raw lower mask still live","unrevoked selected audit","wrong original raw epoch","outside low half"};
    for (unsigned k=0;k<10;++k) {
        Bench h(b,after_b,false_proofs[k]);
        auto x=h.proved();
        auto state=after_b;
        switch (k) {
        case 0: x.key.slot=0; break;
        case 1: x.key.group^=0x80000000u; break;
        case 2: x.before=2; break;
        case 3: x.after=3; break;
        case 4: x.status=1; break;
        case 5: h.d.snapshot_disposed=0; break;
        case 6: h.d.snapshot_valid_mask=1; break;
        case 7: state.revoked=0; break;
        case 8: state.epoch^=0x8000000000000000ull; break;
        default: x.key.base=0x80000000u; x.key.end=0x80000080u; h.drive_scope(x.key); break;
        }
        h.drive_audit(state);
        h.drive_cmd(b,parent_tag); h.d.cmd_valid=1;
        h.prior(x);
        h.quiet();
        h.need(h.d.parked && h.d.protocol_fault && !h.d.cmd_ready && h.n.commands==0 && h.n.issued==0,
               "falsely booked a bad prior typed boundary");
        h.tick(); h.quiet();
        t.tally(h.n);
    }
    const char* foreign[]={"foreign command slot","same low guard tag with foreign full source epoch",
        "foreign execution group","foreign aligned base","foreign exclusive end","current command safety loss"};
    for (unsigned k=0;k<6;++k) {
        Bench h(b,after_b,foreign[k]);
        auto key=b;
        h.prior(h.proved());
        switch (k) {
        case 0: key.slot=0; break;
        case 1: key.source^=0x80000000u; break;
        case 2: key.group^=0x80000000u; break;
        case 3: key.base^=0x100u; break;
        case 4: key.end^=0x100u; break;
        default: h.d.execution_safe=0; break;
        }
        h.take_cmd(key,parent_tag+1);
        h.verify_receipt(k==5?unsafe:bad_command,none);
        h.need(h.d.parked && !h.d.protocol_fault && h.n.issued==0,"typed command denial spent a real request");
        h.tick();
        h.receive(k==5?unsafe:bad_command,none);
        t.tally(h.n);
    }
}

void issued_debt(Totals& t) {
    for (unsigned k=0;k<3;++k) {
        Bench h(b,after_b,k==0?"safety lost while canonical guard offer held":
                          k==1?"scope lost while matching guard response owed":"execution lost before younger stage");
        h.begin();
        h.reveal(0);
        h.tick(); h.offered(0);
        if (k==0) {
            h.d.execution_safe=0; h.d.issue_safe=0;
            for (unsigned wait=0;wait<3;++wait) {
                h.tick(); h.offered(0);
                h.need(h.n.issued==0 && h.d.parked && !h.d.protocol_fault,
                       "new fault retracted prior exact offer or illegally accepted it");
            }
        }
        h.issue(0);
        if (k==1) {
            h.drive_scope(a);
            h.d.execution_safe=0; h.d.issue_safe=0;
            h.tick(); h.quiet();
            h.need(h.d.parked && !h.d.protocol_fault,"actual owed stage was not fenced upon scope loss");
        }
        h.pay(0,h.expected_response(0));
        if (k==2) {
            h.quiet();
            h.d.execution_safe=0;
            h.tick();
        }
        h.verify_receipt(unsafe,w0);
        h.need(h.d.parked && !h.d.protocol_fault && h.n.issued==1 && h.n.paid==1,
               "unsafe original debt did not retain its clean confirmation and stop younger work");
        h.receive(unsafe,w0);
        t.tally(h.n);
    }
}

void foreign_reply(Totals& t) {
    {
        Bench h(b,after_b,"early canonical exact head held through later request acceptance");
        h.begin();
        h.reveal(0);
        h.drive_rsp(h.expected_response(0));
        h.d.guard_rsp_valid=1; h.d.guard_req_ready=0;
        h.offered(0);
        h.tick(); h.offered(0);
        h.need(h.d.protocol_fault && h.d.parked,"early reply did not classify as an actual foreign head");
        h.d.guard_req_ready=1;
        const auto edge=h.tick();
        h.d.guard_req_ready=0;
        h.need(edge.req && !edge.rsp && h.n.issued==1 && h.n.paid==0,"early reply echoed simultaneous real request");
        for (unsigned wait=0;wait<4;++wait) {
            h.settle();
            h.need(h.d.guard_rsp_valid && h.response()==h.expected_response(0),"driver illegally replaced the held head");
            h.quiet(); h.tick();
            h.need(h.n.paid==0 && h.d.protocol_fault,"same held early canonical head later authenticated");
        }
        // This deliberately invalid producer eventually removes the
        // incorrect head. Only after a low VALID cycle can a separately
        // genuine correctly owned head pay the earlier accepted debt.
        h.d.guard_rsp_valid=0;
        h.tick(); h.quiet();
        h.pay(0,h.expected_response(0));
        h.receive(protocol,w0);
        t.tally(h.n);
    }
    const char* malformed[]={"wrong op for true debt","wrong guard tag for true debt",
        "canonical WRITE requires zero payload","canonical WRITE cannot report corrected",
        "error READ requires zero payload","error READ cannot report corrected"};
    for (unsigned k=0;k<6;++k) {
        Bench h(b,after_b,malformed[k]);
        h.begin();
        const unsigned index=k<4?0u:2u;
        for (unsigned before=0;before<index;++before) h.step_operation(before);
        h.reveal(index); h.issue(index);
        auto wrong=h.expected_response(index);
        switch (k) {
        case 0: wrong.op=read_op; break;
        case 1: wrong.tag^=0x80u; break;
        case 2: wrong.data[15]=0x1u; break;
        case 3: wrong.corrected=true; break;
        case 4: wrong.error=true; wrong.data[7]=0x00010000u; break;
        default: wrong.error=true; wrong.corrected=true; break;
        }
        h.drive_rsp(wrong);
        h.d.guard_rsp_valid=1; h.d.result_ready=1;
        for (unsigned wait=0;wait<4;++wait) {
            h.quiet();
            h.need(h.response()==wrong,"driver did not preserve refused lower head");
            h.tick();
            h.need(h.n.paid==index && h.d.parked && h.d.protocol_fault,
                   "foreign head retired an unrelated original debt or minted result");
        }
        // No acceptance is claimed for the preceding illegal head.
        h.d.guard_rsp_valid=0; h.d.result_ready=0;
        h.tick(); h.quiet();
        h.pay(index,h.expected_response(index));
        h.receive(protocol,index==0?w0:Progress{3,3,3,1,1,1});
        t.tally(h.n);
    }
}

void write_failure(Totals& t) {
    for (unsigned k=0;k<2;++k) {
        Bench h(b,after_b,k?"upper genuine matched modeled WRITE error":"lower genuine matched modeled WRITE error");
        h.begin();
        if (k) h.step_operation(0);
        h.reveal(k); h.issue(k);
        h.pay(k,h.expected_response(k,true));
        const Progress p{k?3u:1u,k?3u:1u,k?1u:0u,0,0,0};
        h.verify_receipt(write_error,p);
        for (unsigned wait=0;wait<4;++wait) {
            h.tick(); h.verify_receipt(write_error,p);
        }
        h.need(h.d.parked && !h.d.protocol_fault && h.n.issued==k+1 && h.n.writes==k,
               "paid error was reported as clean confirmation or younger READ occurred");
        h.receive(write_error,p);
        t.tally(h.n);
    }
}

void read_failure(Totals& t) {
    const char* names[]={"clean nonzero protected readback","clean corrected zero readback",
                         "matched modeled upper READ error","corrected nonzero retains corrected classification"};
    for (unsigned k=0;k<4;++k) {
        Bench h(b,after_b,names[k]);
        h.begin();
        h.step_operation(0); h.step_operation(1);
        const unsigned index=k==2?3u:2u;
        if (index==3) h.step_operation(2);
        h.reveal(index); h.issue(index);
        Data nonzero{};
        if (k==0 || k==3) nonzero[15]=0x80000000u;
        h.pay(index,h.expected_response(index,k==2,k==1 || k==3,nonzero));
        const Progress p{3,3,3,index==3?3u:1u,index==3?3u:1u,index==3?1u:0u};
        const Status status=k==0?read_mismatch:k==2?read_error:read_corrected;
        h.need(h.d.parked && !h.d.protocol_fault && h.n.writes==2,
               "read verification conflated real write confirmations with its distinct read outcome");
        h.receive(status,p);
        t.tally(h.n);
    }
}

void final_recheck(Totals& t) {
    for (unsigned k=0;k<3;++k) {
        Bench h(b,after_b,k==0?"late transport fault after last paid clean read":
                k==1?"late current DCR/execution safety loss after last paid clean read":
                     "late selected authority drift after last paid clean read");
        h.begin();
        for (unsigned op=0;op<4;++op) h.step_operation(op);
        h.quiet();
        h.need(h.n.paid==4 && h.n.verified==2 && h.n.receipts==0 && !h.d.parked,
               "last paid clean read was not held for a later independent check");
        h.d.result_ready=1;
        if (k==0) h.d.transport_fault=1;
        if (k==1) h.d.execution_safe=0;
        if (k==2) h.d.scope_source_epoch^=0x80000000u;
        h.quiet();
        const auto gate=h.tick();
        h.need(!gate.receipt && !gate.req && !gate.rsp,"same last physical debt produced false early success");
        h.d.result_ready=0;
        h.verify_receipt(unsafe,all);
        h.need(h.d.parked && !h.d.protocol_fault,"later boundary failure did not fence old scope");
        h.receive(unsafe,all);
        t.tally(h.n);
    }
}

void held_result(Totals& t) {
    Bench h(a,after_a,"earned receipt retained across unrelated new fault");
    h.begin();
    for (unsigned op=0;op<4;++op) h.step_operation(op);
    h.quiet(); h.tick();
    h.verify_receipt(ok,all);
    h.tick(); // sampled actual VALID&&!READY, paid lower debt already settled
    h.d.issue_safe=0; h.d.execution_safe=0; h.d.transport_fault=1;
    h.drive_scope(b);
    h.drive_audit(after_b);
    h.drive_rsp(h.expected_response(3));
    h.d.guard_rsp_valid=1; // old unsolicited echo cannot alter already presented result
    for (unsigned wait=0;wait<5;++wait) {
        h.verify_receipt(ok,all);
        h.tick();
        h.need(h.d.parked && h.d.protocol_fault && !h.d.guard_rsp_ready,
               "after-earned fault failed to park additional traffic or tried to spend old echo");
    }
    h.receive(ok,all);
    h.need(h.d.parked && h.d.protocol_fault && h.n.commands==1 && h.n.paid==4 && h.n.receipts==1,
           "paid held old success incorrectly cleared fault/remounted source");
    t.tally(h.n);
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
            positive(t,b,after_b,"slot B preserves peer eligibility at exclusive low-half end");
            positive(t,a,after_a,"slot A preserves a previously revoked peer record");
        } else if (mode=="--authorization") {
            label="authorization"; authorization(t);
        } else if (mode=="--issued-debt") {
            label="issued_debt"; issued_debt(t);
        } else if (mode=="--foreign-reply") {
            label="foreign_reply"; foreign_reply(t);
        } else if (mode=="--write-failure") {
            label="write_failure"; write_failure(t);
        } else if (mode=="--read-failure") {
            label="read_failure"; read_failure(t);
        } else if (mode=="--final-recheck") {
            label="final_recheck"; final_recheck(t);
        } else if (mode=="--held-result") {
            label="held_result"; held_result(t);
        } else {
            throw std::runtime_error("unknown isolated selector");
        }
        std::cout<<"PASS dxa_failed_source_zero_maintenance_owner_"<<label
                 <<" checks="<<t.checks<<" cycles="<<t.cycles<<" cases="<<t.cases
                 <<" prior_pulses="<<t.prior_pulses<<" commands="<<t.commands<<" issued="<<t.issued<<" paid="<<t.paid
                 <<" confirmed_writes="<<t.writes<<" verified_reads="<<t.verified<<" receipts="<<t.receipts
                 <<" request_held="<<t.request_held<<" result_held="<<t.result_held<<" status_mask="<<t.statuses<<'\n';
        return 0;
    } catch (const std::exception& e) {
        std::cerr<<"FAIL dxa_failed_source_zero_maintenance_owner: "<<e.what()<<'\n';
        return 1;
    }
}

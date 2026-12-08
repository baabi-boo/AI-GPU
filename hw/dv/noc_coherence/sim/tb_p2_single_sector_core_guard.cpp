// SPDX-License-Identifier: Apache-2.0
//
// Isolated two-port guard verification. The downstream records are a
// deterministic model of the typed stock interface, not a NoC, cache, or PHY.
#include "VVX_p2_single_sector_core_guard.h"
#include "p2_golden_ref.h"
#include "verilated.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <iostream>
#include <limits>
#include <optional>
#include <stdexcept>
#include <string>
#include <tuple>
#include <vector>

namespace {
using namespace p2_ref;
using Word = std::uint64_t;
constexpr unsigned Ports=2, Never=std::numeric_limits<unsigned>::max();
constexpr std::size_t ReqBits=659, RspBits=592;
constexpr std::size_t ReqWords=(Ports*ReqBits+31)/32, RspWords=(Ports*RspBits+31)/32;
static_assert(ReqWords==42&&RspWords==37);
constexpr Word A=0x2000, UpperA=0x2040, X=0x2200, Y=0x2400;
constexpr Word H=0xffffff80ULL, Outside=0x2880, AboveRange=0x100002000ULL;
constexpr Word LowBase=0x2000, LowEnd=0x2840, HighBase=0xffffff00ULL, HighEnd=0x100000000ULL;
constexpr unsigned Ident=0xa5;

constexpr bool bit(Word x,unsigned p){return ((x>>p)&1)!=0;}
constexpr unsigned home(Word a){const auto g=a>>8;return unsigned((g^(g>>4)^(g>>9))&1);}
constexpr unsigned partition(Word a){return home(a)?6u:1u;}
constexpr bool same_line(Word a,Word b){return (a>>7)==(b>>7);}
static_assert(home(A)==0&&home(X)==0&&home(Y)==0&&home(H)==1&&home(Outside)==0);
static_assert(same_line(A,UpperA)&&!(Outside&127u)&&Outside>=LowEnd);
static_assert(H+64<=HighEnd&&AboveRange>HighEnd&&(AboveRange&0xffffffffULL)==A);
constexpr auto Gets=CohReqOp::COH_REQ_GETS;
constexpr auto Getm=CohReqOp::COH_REQ_GETM;
constexpr auto Putm=CohReqOp::COH_REQ_PUTM;
constexpr auto Upgrade=CohReqOp::COH_REQ_UPGRADE;
constexpr auto DataS=CohRspOp::COH_RSP_DATA_S;
constexpr auto DataE=CohRspOp::COH_RSP_DATA_E;
constexpr auto DataM=CohRspOp::COH_RSP_DATA_M;
constexpr auto WbAck=CohRspOp::COH_RSP_WB_ACK;
constexpr auto Nack=CohRspOp::COH_RSP_NACK;
constexpr auto Err=CohRspOp::COH_RSP_ERR;
constexpr auto I=MoesiStable::MOESI_I;
constexpr auto S=MoesiStable::MOESI_S;
constexpr auto E=MoesiStable::MOESI_E;
constexpr auto M=MoesiStable::MOESI_M;

bool equal(const CohReq& a,const CohReq& b) {
    return std::tie(a.valid,a.txn_id,a.src_node,a.src_die,a.op,a.amo_op,a.dtype,a.addr,a.sector_mask,
                    a.wdata,a.cmp_data,a.mig_part_id,a.qos,a.poison)
        == std::tie(b.valid,b.txn_id,b.src_node,b.src_die,b.op,b.amo_op,b.dtype,b.addr,b.sector_mask,
                    b.wdata,b.cmp_data,b.mig_part_id,b.qos,b.poison);
}
bool equal(const CohRsp& a,const CohRsp& b) {
    return std::tie(a.valid,a.txn_id,a.src_node,a.dst_node,a.rsp_op,a.grant_state,a.addr,a.data,a.sector_mask,
                    a.dirty,a.ecc_ce,a.ecc_ue,a.poison)
        == std::tie(b.valid,b.txn_id,b.src_node,b.dst_node,b.rsp_op,b.grant_state,b.addr,b.data,b.sector_mask,
                    b.dirty,b.ecc_ce,b.ecc_ue,b.poison);
}
Sector512 words(unsigned id) {
    Sector512 s{};
    for(unsigned i=0;i<s.size();++i)
        s[i]=(0x064ce1bef6859bd3ULL^Word(id)*0x0102040810204081ULL)+i*0x0706031235300691ULL;
    return s;
}
CohReq request(unsigned p,Word a,unsigned id,CohReqOp op=Gets) {
    CohReq r{};
    r.valid=true;r.txn_id=std::uint8_t(id);r.src_node=std::uint8_t(p);r.src_die=0;
    r.op=op;r.addr=a;r.sector_mask=1;r.mig_part_id=std::uint8_t(partition(a));r.qos=std::uint8_t(1+p);
    if(op==Putm)r.wdata=words(id);
    return r;
}
CohRsp result(const CohReq& req,unsigned p,CohRspOp op,Word seed=0) {
    CohRsp r{};
    r.valid=true;r.txn_id=req.txn_id;r.src_node=0;r.dst_node=std::uint8_t(p);
    r.rsp_op=op;r.addr=req.addr;r.sector_mask=req.sector_mask;
    if(op==DataE||op==DataS||op==DataM) {
        r.grant_state=op==DataE?E:op==DataS?S:M;
        r.data=words(unsigned(seed));
    } else {
        r.grant_state=I;
    }
    if(op==Err){r.poison=true;r.ecc_ue=true;}
    return r;
}
CohRsp local_result(const CohReq& q,unsigned p) {
    auto r=result(q,p,Err);
    r.ecc_ue=false;
    return r;
}
bool lawful(const CohReq& r,unsigned p) {
    const auto h=home(r.addr);
    const auto lo=h?HighBase:LowBase, hi=h?HighEnd:LowEnd;
    return r.valid&&r.src_node==p&&r.src_die==0&&!r.poison&&
           (r.op==Gets||r.op==Getm||r.op==Putm)&&
           !(r.addr&127u)&&r.sector_mask==1&&r.mig_part_id==partition(r.addr)&&
           r.addr>=lo&&r.addr+64<=hi;
}

enum class Mode {Directed,SameLine,Early};
enum class Stage {Idle,Offer,Wait,HoldStock,HoldLocal};
struct Job {
    unsigned port=0;
    CohReq request{};
    bool stock=false;
    unsigned capture=Never,issue=Never,response=Never,pay=Never;
};
struct Slot {
    Stage stage=Stage::Idle;
    std::optional<unsigned> job{};
    CohRsp held{};
    bool fault=false;
};
struct Step {
    std::array<bool,Ports> captured{},issued{},taken_stock{},paid{},unexpected{};
    std::array<CohRsp,Ports> stock_sample{};
    std::array<bool,Ports> same_line_block{},slot_block{};
    bool tie=false;
};
struct Counts {
    unsigned core_captures=0,soc_issues=0,soc_responses=0,core_responses=0;
    unsigned local_captures=0,local_receipts=0,old_stock_hold=0,local_hold=0;
    unsigned offer_hold=0,same_slot_block=0,same_line_wins=0,same_line_block=0;
    unsigned peer_while_offer=0,peer_while_stock=0,peer_while_local=0;
    unsigned early_visible=0,blocked_after_issue=0,stock_err=0,stock_nack=0;
};

class Bench {
    VVX_p2_single_sector_core_guard d;
    const Mode mode;
    const char* phase="reset";
    unsigned cycle=0,checks=0;
    Counts n{};
    std::vector<Job> jobs;
    std::array<Slot,Ports> slots{};
    std::array<std::optional<unsigned>,Ports> offer{};
    std::array<std::optional<CohRsp>,Ports> soc_source{};
    unsigned preference=0,request_ready=0,receipt_ready=0;
    std::optional<unsigned> premature_job{};

    void need(bool ok,const char* msg) {
        ++checks;
        if(!ok)throw std::runtime_error("cycle="+std::to_string(cycle)+" phase="+phase+" "+msg);
    }
    template<class P> void until(P cond,const char* msg) {
        for(unsigned wait=0;wait<100&&!cond();++wait)tick();
        need(cond(),msg);
    }
    void step(unsigned count){while(count--)tick();}
    unsigned slot_job(unsigned p) {
        need(slots[p].job.has_value(),"scoreboard lost an actual previously accepted claimant");
        return *slots[p].job;
    }
    bool line_owned(const Slot& s)const{
        return s.stage==Stage::Offer||s.stage==Stage::Wait||s.stage==Stage::HoldStock;
    }
    bool is_wait(const Slot& s)const{return s.stage==Stage::Wait;}
    void drive() {
        wide_zero<ReqWords>(d.core_req_in.data());
        wide_zero<RspWords>(d.soc_rsp_in.data());
        for(unsigned p=0;p<Ports;++p) {
            if(offer[p])pack_coh_req(d.core_req_in.data(),ReqWords,p*ReqBits,jobs[*offer[p]].request);
            if(soc_source[p])pack_coh_rsp(d.soc_rsp_in.data(),RspWords,p*RspBits,*soc_source[p]);
        }
        d.soc_req_ready=request_ready;d.core_rsp_ready=receipt_ready;
    }
    // The actual model-facing peer transmits only defined typed outcomes in
    // this matrix. No stock credit is inferred by looking at public VALID alone.
    bool reply_matches(unsigned p,const CohRsp& r) {
        if(!is_wait(slots[p])||slots[p].fault)return false;
        const auto& q=jobs[slot_job(p)].request;
        if(!r.valid||r.txn_id!=q.txn_id||r.addr!=q.addr||r.sector_mask!=q.sector_mask||r.src_node!=0||r.dst_node!=p)
            return false;
        if(r.rsp_op==Err)
            return r.grant_state==I&&r.data==Sector512{}&&r.poison&&r.ecc_ue;
        if(r.rsp_op==Nack)
            return r.grant_state==I&&r.data==Sector512{}&&!r.poison&&!r.ecc_ue&&!r.dirty;
        if(r.poison||r.ecc_ue)return false;
        if(q.op==Gets)
            return (r.rsp_op==DataE&&r.grant_state==E)||(r.rsp_op==DataS&&r.grant_state==S);
        if(q.op==Getm)
            return r.rsp_op==DataM&&r.grant_state==M;
        return q.op==Putm&&r.rsp_op==WbAck&&r.grant_state==I&&r.data==Sector512{}&&!r.dirty;
    }

    Step observe() {
        Step edge;
        need(d.configuration_ok,"fixed lower-sector geometry was not configured");
        std::array<bool,Ports> ready{},eligible_stock{};
        for(unsigned p=0;p<Ports;++p) {
            const auto& s=slots[p];const auto& other=slots[p^1u];
            need(bit(d.core_busy,p)==(s.stage!=Stage::Idle),
                 "public busy disagrees with the captured capacity-one transaction");
            const CohReq q=unpack_coh_req(d.core_req_in.data(),ReqWords,p*ReqBits);
            const CohRsp r=unpack_coh_rsp(d.soc_rsp_in.data(),RspWords,p*RspBits);
            need(q.valid==offer[p].has_value()&&(!offer[p]||equal(q,jobs[*offer[p]].request))&&
                 r.valid==soc_source[p].has_value()&&(!soc_source[p]||equal(r,*soc_source[p])),
                 "test itself changed a packed source offer");
            const bool match=reply_matches(p,r);
            edge.unexpected[p]=r.valid&&!match;
            // Exact product diagnostic is registered on the first refusal edge.
            need(bit(d.core_protocol_fault,p)==s.fault,
                 "sticky per-port unexpected-responder diagnostic was lost or spread to a clean peer");
            need(bit(d.soc_rsp_ready,p)==match,
                 "an early/unowned/blocked stock response was paid or an exact prior owner was denied");
            if(match){edge.taken_stock[p]=true;edge.stock_sample[p]=r;}
            if(premature_job&&p==jobs[*premature_job].port) {
                const auto& j=jobs[*premature_job];
                need(r.valid&&equal(r,result(j.request,p,DataE,0x1a7u))&&!match,
                     "unchanged early modeled response was later reinterpreted as a legitimate owned payment");
                ++n.early_visible;
                if(j.issue!=Never)++n.blocked_after_issue;
            }

            ready[p]=s.stage==Stage::Idle&&!s.fault&&!r.valid;
            eligible_stock[p]=q.valid&&lawful(q,p);
            if(ready[p]&&eligible_stock[p]&&line_owned(other)&&
               same_line(q.addr,jobs[slot_job(p^1u)].request.addr)) {
                edge.same_line_block[p]=true;ready[p]=false;
            }
            edge.slot_block[p]=q.valid&&s.stage!=Stage::Idle;
        }
        if(ready[0]&&ready[1]&&eligible_stock[0]&&eligible_stock[1]&&
           same_line(jobs[*offer[0]].request.addr,jobs[*offer[1]].request.addr)) {
            edge.tie=true;ready[preference^1u]=false;edge.same_line_block[preference^1u]=true;
        }
        for(unsigned p=0;p<Ports;++p) {
            const auto& s=slots[p];
            // Prospective READY in an otherwise empty idle slot may be
            // harmless, but every real offer and every busy/faulted slot
            // is checked at its actual accepted edge.
            if(offer[p]||s.stage!=Stage::Idle||s.fault||soc_source[p])
                need(bit(d.core_req_ready,p)==ready[p],
                     "core intake violated one-owner or live 128-byte same-line serialization");
            edge.captured[p]=offer[p].has_value()&&bit(d.core_req_ready,p);

            const CohReq sq=unpack_coh_req(d.soc_req_out.data(),ReqWords,p*ReqBits);
            need(sq.valid==(s.stage==Stage::Offer),
                 "lawful registered request withdrew or local error was forwarded to stock");
            if(sq.valid) {
                const auto& j=jobs[slot_job(p)];
                need(j.stock&&j.capture<cycle&&j.issue==Never&&equal(sq,j.request),
                     "actual held downstream request changed full packed operation, operand, address or namespace");
                if(bit(d.soc_req_ready,p))edge.issued[p]=true;
                else ++n.offer_hold;
            }
            const bool hold_local=s.stage==Stage::HoldLocal;
            const bool hold_stock=s.stage==Stage::HoldStock;
            const CohRsp cr=unpack_coh_rsp(d.core_rsp_out.data(),RspWords,p*RspBits);
            need(cr.valid==(hold_local||hold_stock),
                 "local error or original stock response was omitted, fabricated, or duplicated");
            if(cr.valid) {
                const auto& j=jobs[slot_job(p)];
                need(j.capture<cycle&&j.pay==Never&&equal(cr,s.held)&&
                     (hold_local?(!j.stock&&j.issue==Never&&j.response==Never):
                                 (j.stock&&j.issue<j.response&&j.response<cycle)),
                     "held response changed exact accepted identity, payload, type, mask, poison or ECC flags");
                if(bit(d.core_rsp_ready,p))edge.paid[p]=true;
                else if(hold_local)++n.local_hold;
                else ++n.old_stock_hold;
            }
        }
        return edge;
    }
    void commit(const Step& a) {
        if(a.tie) {
            need(a.captured[preference]&&!a.captured[preference^1u],
                 "same-line ARBITRATION did not award exactly one real eligible request");
            preference^=1u;++n.same_line_wins;
        }
        for(unsigned p=0;p<Ports;++p) {
            if(a.paid[p]&&slots[p].stage==Stage::HoldStock) {
                switch(slots[p^1u].stage) {
                case Stage::Offer:++n.peer_while_offer;break;
                case Stage::HoldStock:++n.peer_while_stock;break;
                case Stage::HoldLocal:++n.peer_while_local;break;
                default:break;
                }
            }
        }
        for(unsigned p=0;p<Ports;++p) {
            auto& s=slots[p];
            n.same_slot_block+=a.slot_block[p];
            n.same_line_block+=a.same_line_block[p];
            if(a.unexpected[p])s.fault=true;
            if(a.captured[p]) {
                need(s.stage==Stage::Idle&&offer[p].has_value()&&!s.job,
                     "fixture observed two accepted front owners on one slot");
                const auto i=*offer[p];auto& j=jobs[i];
                need(j.capture==Never,"original offered record was accepted twice");
                s.job=i;j.capture=cycle;offer[p].reset();++n.core_captures;
                if(j.stock)s.stage=Stage::Offer;
                else{s.stage=Stage::HoldLocal;s.held=local_result(j.request,p);++n.local_captures;}
            }
            if(a.issued[p]) {
                auto& j=jobs[slot_job(p)];
                need(s.stage==Stage::Offer&&j.capture<cycle&&j.issue==Never,
                     "stock request fired on original capture edge or twice");
                j.issue=cycle;s.stage=Stage::Wait;++n.soc_issues;
            }
            if(a.taken_stock[p]) {
                auto& j=jobs[slot_job(p)];
                need(s.stage==Stage::Wait&&j.issue<cycle&&j.response==Never&&!s.fault,
                     "stock accepted without a true prior legal downstream issue");
                j.response=cycle;s.stage=Stage::HoldStock;s.held=a.stock_sample[p];
                soc_source[p].reset();++n.soc_responses;
                n.stock_err+=s.held.rsp_op==Err;
                n.stock_nack+=s.held.rsp_op==Nack;
            }
            if(a.paid[p]) {
                auto& j=jobs[slot_job(p)];
                need(s.stage==Stage::HoldLocal||s.stage==Stage::HoldStock,
                     "original public terminal consumed an unregistered outcome");
                if(s.stage==Stage::HoldLocal)++n.local_receipts;
                j.pay=cycle;s.stage=Stage::Idle;s.job.reset();s.held=CohRsp{};++n.core_responses;
            }
        }
    }
    void tick() {
        need(cycle<450,"guard fixture exceeded its explicit clock bound");
        d.clk=0;drive();d.eval();
        Step edge;
        if(d.reset) {
            need(d.configuration_ok&&!d.core_req_ready&&!d.soc_rsp_ready&&!d.core_busy&&!d.core_protocol_fault&&
                 !unpack_coh_req(d.soc_req_out.data(),ReqWords,0).valid&&
                 !unpack_coh_req(d.soc_req_out.data(),ReqWords,ReqBits).valid&&
                 !unpack_coh_rsp(d.core_rsp_out.data(),RspWords,0).valid&&
                 !unpack_coh_rsp(d.core_rsp_out.data(),RspWords,RspBits).valid,
                 "synchronous common reset published a request, response or new acceptance");
        } else edge=observe();
        d.clk=1;d.eval();
        if(!d.reset)commit(edge);
        ++cycle;d.clk=0;drive();d.eval();
    }
    void reset() {
        d.clk=0;d.reset=1;request_ready=receipt_ready=0;
        // Initialize the synchronous state before checking reset-qualified outputs.
        d.clk=0;drive();d.eval();
        d.clk=1;d.eval();++cycle;
        step(3);d.reset=0;tick();
    }
    unsigned post(unsigned p,const CohReq& q,bool stock) {
        need(!offer[p]&&q.valid&&lawful(q,p)==stock,"wrong profile or replaced live original offer in test");
        const auto i=unsigned(jobs.size());jobs.push_back(Job{p,q,stock});
        offer[p]=i;return i;
    }
    void accept_offer(unsigned j) {
        until([&]{return jobs[j].capture!=Never;},"original requester never received a true accepted credit");
    }
    void stock_reply(unsigned j,CohRspOp op,Word seed=0,bool ce=false,bool dirty=false) {
        const auto p=jobs[j].port;
        until([&]{return jobs[j].issue!=Never;},"legal original record never paid the authentic downstream offer");
        need(!soc_source[p]&&slot_job(p)==j,"test tried to supersede an offered model response");
        auto r=result(jobs[j].request,p,op,seed);r.ecc_ce=ce;r.dirty=dirty;soc_source[p]=r;
        until([&]{return jobs[j].response!=Never;},"exact modeled stock response never paid its live guard debt");
    }
    void take(unsigned j,unsigned delay=0) {
        const auto p=jobs[j].port;
        until([&]{return slots[p].job==j&&(slots[p].stage==Stage::HoldStock||slots[p].stage==Stage::HoldLocal);},
              "expected registered core terminal never appeared");
        step(delay);
        receipt_ready|=1u<<p;tick();receipt_ready&=~(1u<<p);
        need(jobs[j].pay!=Never&&slots[p].stage==Stage::Idle,
             "the originally held core terminal was not accepted exactly once");
    }
    void forward_now(unsigned j,CohRspOp op,Word seed=0) {
        stock_reply(j,op,seed);take(j);
    }
    void ready_for(unsigned p) {request_ready|=1u<<p;}
    void hold_requests(unsigned p) {request_ready&=~(1u<<p);}
    void local_case(unsigned p,const CohReq& r,bool immediate) {
        const auto old_stock=n.soc_issues;
        const auto j=post(p,r,false);
        if(immediate) {
            receipt_ready|=1u<<p;
            accept_offer(j);
            need(jobs[j].pay==Never,"new error was fabricated on the original request acceptance edge");
            tick();receipt_ready&=~(1u<<p);
            need(jobs[j].pay==jobs[j].capture+1,"already-ready local ERR did not pay its first registered offer");
        } else {
            accept_offer(j);take(j,6);
        }
        need(n.soc_issues==old_stock&&jobs[j].issue==Never&&jobs[j].response==Never,
             "rejected local shape actually reached stock");
    }

    void directed() {
        phase="disjoint_same_ID_peer_vs_original_held_request";
        const auto old=post(1,request(1,A,Ident),true);
        accept_offer(old);hold_requests(1);step(8);
        ready_for(0);
        const auto peer=post(0,request(0,H,Ident),true);
        forward_now(peer,DataE,Ident);
        need(jobs[peer].pay!=Never&&jobs[old].issue==Never&&n.peer_while_offer==1&&
             jobs[old].request.txn_id==jobs[peer].request.txn_id,
             "independent same-number lawful peer did not pay while older real SOC offer remained unaccepted");

        phase="local_same_line_deny_does_not_take_peer_stock_reservation";
        auto upper=request(0,UpperA,0x39);upper.sector_mask=2;
        local_case(0,upper,true);
        need(jobs[old].issue==Never&&slots[1].stage==Stage::Offer&&n.local_receipts==1,
             "a local unsupported sibling either waited on another port's old line or displaced its stock offer");

        phase="old_stock_result_then_same_node_pending_invalid";
        ready_for(1);
        stock_reply(old,DataE,0x239u,true);
        auto mask=request(1,A,0x3b);mask.sector_mask=3;
        const auto bad=post(1,mask,false);
        const auto older_responses=n.soc_responses;
        step(7);
        need(jobs[bad].capture==Never&&slots[1].stage==Stage::HoldStock,
             "same-node local shape stole an originally accepted held stock result");
        const auto own=post(0,request(0,H,0x40,Getm),true);
        forward_now(own,DataM,0x401u);
        need(jobs[bad].capture==Never&&jobs[old].pay==Never&&n.peer_while_stock==1&&n.soc_responses==older_responses+1,
             "independent valid GETM failed to pay while the old full original reply still held");
        take(old);
        need(jobs[bad].capture==Never,"fresh local request reused capacity on old stock public pay edge");

        phase="held_immutable_local_ERR_with_peer_valid_putm";
        accept_offer(bad);step(8);
        const auto dirty=post(0,request(0,H,0x41,Putm),true);
        forward_now(dirty,WbAck);
        need(jobs[bad].pay==Never&&jobs[bad].issue==Never&&n.peer_while_local==1,
             "held local result either borrowed old P2 transport or prevented independent PUTM");
        take(bad);
        const auto fresh=post(1,request(1,X,0x3b),true); // Reuse numeric ID only after exact local pay.
        forward_now(fresh,DataE,0x3bu);
        need(jobs[fresh].capture>jobs[bad].pay&&jobs[fresh].response>jobs[fresh].issue,
             "first valid new lower request failed to route after prior independent local error payment");

        phase="distinct_local_profiles_and_matching_stock_non_success";
        local_case(1,request(1,UpperA,0x57),false); // Isolate address-bit denial with an otherwise legal mask.
        local_case(1,request(1,Outside,0x51),false);
        local_case(1,request(1,AboveRange,0x56),false);
        auto wrong_part=request(0,H,0x52);wrong_part.mig_part_id=1;
        local_case(0,wrong_part,false);
        auto wrong_src=request(1,A,0x53);wrong_src.src_node=0;
        local_case(1,wrong_src,true); // Local destination must remain physical core1.
        local_case(1,request(1,A,0x58,Upgrade),false);
        const auto nack=post(1,request(1,X,0x54,Getm),true);
        stock_reply(nack,Nack,0,true);take(nack,4);
        const auto media=post(0,request(0,H,0x55),true);
        stock_reply(media,Err,0,true,true);take(media,4);
        step(4);
        need(n.core_captures==15&&n.core_responses==15&&n.local_captures==8&&n.local_receipts==8&&
             n.soc_issues==7&&n.soc_responses==7&&n.stock_err==1&&n.stock_nack==1&&
             n.same_slot_block>=7&&n.old_stock_hold>=7&&n.local_hold>=8&&n.offer_hold>=8&&
             n.peer_while_offer==1&&n.peer_while_stock==1&&n.peer_while_local==1&&
             !n.same_line_wins&&!n.early_visible&&!d.core_protocol_fault,
             "directed matrix did not prove all exact normal, denied, retained and independently routed record outcomes");
    }
    void arbitration_round(Word a,unsigned id,unsigned winner) {
        const auto t0=post(0,request(0,a,id),true);
        const auto t1=post(1,request(1,a,id),true);
        const unsigned first=winner==0?t0:t1,later=winner==0?t1:t0;
        tick();
        need(jobs[first].capture==cycle-1&&jobs[later].capture==Never&&
             slots[winner].job==first&&offer[winner^1u]==later,
             "simultaneous lawful same-line contenders did not produce the proper singular real capture");
        stock_reply(first,DataE,id);
        step(9);
        need(jobs[later].capture==Never&&jobs[first].pay==Never&&
             slots[winner].stage==Stage::HoldStock&&offer[winner^1u]==later,
             "same-line loser withdrew or was admitted by a merely paid downstream response");
        take(first);
        need(jobs[later].capture==Never&&offer[winner^1u]==later,
             "same-line loser spent old public pay edge instead of waiting for registered release");
        accept_offer(later);
        need(jobs[later].capture>jobs[first].pay,"same-line successor capture preceded true older public payment");
        forward_now(later,DataS,id);
    }
    void same_line_mode() {
        phase="same_line_two_valid_contenders_first_turn";
        ready_for(0);ready_for(1);
        arbitration_round(X,0x71,0);
        phase="genuine_nonconflicting_request_does_not_advance_same_line_turn";
        const auto intervening=post(0,request(0,H,0x70),true);
        forward_now(intervening,DataE,0x702u);
        phase="same_line_two_valid_contenders_rotated_turn";
        arbitration_round(Y,0x72,1);
        step(4);
        need(n.core_captures==5&&n.core_responses==5&&n.soc_issues==5&&n.soc_responses==5&&
             n.same_line_wins==2&&n.same_line_block>=22&&!n.local_captures&&!n.early_visible&&
             !d.core_protocol_fault,
             "same-line serialization did not exercise both actual fair turns and a separate unopposed legal request");
    }
    void early_mode() {
        phase="same_exact_typed_responder_visible_before_legitimate_issue";
        const auto old=post(1,request(1,A,Ident),true);
        accept_offer(old);step(5);
        need(slots[1].stage==Stage::Offer&&jobs[old].issue==Never,
             "early-responder case never set up an already acquired, genuinely backpressured downstream offer");
        premature_job=old;
        soc_source[1]=result(jobs[old].request,1,DataE,0x1a7u);
        step(8);
        need(jobs[old].issue==Never&&slots[1].fault&&slots[1].stage==Stage::Offer&&d.core_protocol_fault==2,
             "early valid did not park only its port or withdrew the original accepted request");

        phase="old_stable_response_remains_unpayable_through_actual_issue";
        ready_for(1);
        until([&]{return jobs[old].issue!=Never;},"already-offered old request was withdrawn when downstream eventually accepted");
        need(slots[1].stage==Stage::Wait&&jobs[old].response==Never&&jobs[old].pay==Never,
             "early held response retired concurrently with first valid downstream request acceptance");
        step(12);
        ready_for(0);
        const auto peer=post(0,request(0,H,Ident),true);
        forward_now(peer,DataE,0x23du);
        step(5);
        need(soc_source[1]&&slots[1].fault&&d.core_protocol_fault==2&&slots[1].stage==Stage::Wait&&
             jobs[old].response==Never&&jobs[old].pay==Never&&jobs[peer].pay!=Never&&
             n.core_captures==2&&n.soc_issues==2&&n.soc_responses==1&&n.core_responses==1&&
             n.early_visible>=20&&n.blocked_after_issue>=17&&!n.local_captures&&!n.same_line_wins,
             "stable matching early response was consumed after real issue, or blocked outside its own port");
    }
    void close() {
        need(!offer[0]&&!offer[1],"fixture ended with a withdrawn requester offer");
        for(unsigned p=0;p<Ports;++p) {
            if(premature_job&&p==jobs[*premature_job].port)
                need(slots[p].stage==Stage::Wait&&slots[p].fault&&soc_source[p].has_value(),
                     "early-responder test must not claim restoration or erase genuine unresolved debt");
            else
                need(slots[p].stage==Stage::Idle&&!slots[p].fault&&!soc_source[p],
                     "ordinary guard port ended with unverified debt or unexpected fault");
        }
        for(unsigned i=0;i<jobs.size();++i) {
            const auto& j=jobs[i];
            need(j.capture!=Never,"a directed job was never really accepted");
            if(premature_job&&i==*premature_job) {
                need(j.issue!=Never&&j.capture<j.issue&&j.response==Never&&j.pay==Never,
                     "isolated early test closed an unowned terminal");
            } else if(j.stock) {
                need(j.capture<j.issue&&j.issue<j.response&&j.response<j.pay&&j.pay!=Never,
                     "stock/native-stub acceptance sequence was not strictly own request, issue, response, public pay");
            } else {
                need(j.issue==Never&&j.response==Never&&j.pay!=Never&&j.capture<j.pay,
                     "local typed rejection was unowned, touched stock, or disappeared before payment");
            }
        }
    }
public:
    explicit Bench(Mode m):mode(m){}
    void execute() {
        reset();
        if(mode==Mode::Directed)directed();else if(mode==Mode::SameLine)same_line_mode();else early_mode();
        close();d.final();
        const char* label=mode==Mode::Directed?"directed":mode==Mode::SameLine?"same_line":"early_response";
        std::cout<<"PASS p2_single_sector_core_guard_"<<label
                 <<" checks="<<checks<<" cycles="<<cycle
                 <<" core_captures="<<n.core_captures<<" soc_issues="<<n.soc_issues
                 <<" soc_responses="<<n.soc_responses<<" core_responses="<<n.core_responses
                 <<" local_captures="<<n.local_captures<<" local_receipts="<<n.local_receipts
                 <<" old_stock_hold="<<n.old_stock_hold<<" local_hold="<<n.local_hold
                 <<" offer_hold="<<n.offer_hold<<" same_slot_block="<<n.same_slot_block
                 <<" same_line_wins="<<n.same_line_wins<<" same_line_block="<<n.same_line_block
                 <<" peer_while_offer="<<n.peer_while_offer<<" peer_while_stock="<<n.peer_while_stock
                 <<" peer_while_local="<<n.peer_while_local<<" early_visible="<<n.early_visible
                 <<" blocked_after_issue="<<n.blocked_after_issue<<" stock_err="<<n.stock_err
                 <<" stock_nack="<<n.stock_nack<<" protocol_fault="<<unsigned(d.core_protocol_fault)<<'\n';
    }
};
} // namespace

int main(int argc,char** argv) {
    try {
        Mode mode=Mode::Directed;
        if(argc==2&&std::string(argv[1])=="--same-line")mode=Mode::SameLine;
        else if(argc==2&&std::string(argv[1])=="--early-response")mode=Mode::Early;
        else if(argc!=1)throw std::invalid_argument("expected no argument, --same-line, or --early-response");
        Verilated::commandArgs(argc,argv);
        Bench(mode).execute();
        return 0;
    } catch(const std::exception& e) {
        std::cerr<<"FAIL p2_single_sector_core_guard: "<<e.what()<<'\n';
        return 1;
    }
}

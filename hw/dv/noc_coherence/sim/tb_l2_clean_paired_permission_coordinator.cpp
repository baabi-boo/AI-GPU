// SPDX-License-Identifier: Apache-2.0
// Clocked pin oracle for the optional paired permission coordinator.
// The storage and directory responders are independent typed BFMs, not
// evidence of an installed SRAM row, a mesh, or a physical HBM operation.
#include "VVX_l2_clean_paired_permission_coordinator.h"
#include "p2_golden_ref.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <limits>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Addr=std::uint64_t;
using Word=std::uint32_t;
using Data=p2_ref::Sector512;
using Req=p2_ref::CohReq;
using Rsp=p2_ref::CohRsp;
using Qop=p2_ref::CohReqOp;
using Aop=p2_ref::CohRspOp;
using Grant=p2_ref::MoesiStable;
using QBits=std::array<Word,21>;
using ABits=std::array<Word,19>;
constexpr Addr A=0x2000, U=0x2040, Alias=UINT64_C(0x100002000);
constexpr unsigned Home=0, Part=1, StorWay=0, DirWay=3, Hold=8;
constexpr unsigned Never=std::numeric_limits<unsigned>::max();
constexpr int Absent=-1;
constexpr unsigned ReadHit=0, ReadFilled=1, StorageMedia=8;
constexpr unsigned Acquire=0, Release=1, Applied=0, Already=1, NotReader=6, DirCe=7;
constexpr auto GetS=Qop::COH_REQ_GETS, PutS=Qop::COH_REQ_PUTS;
constexpr auto Shared=Aop::COH_RSP_DATA_S, Ack=Aop::COH_RSP_WB_ACK, Nack=Aop::COH_RSP_NACK;
constexpr Addr permission_row(unsigned lower,unsigned upper) {
    return (lower|upper)==0?0:((A>>7)<<9)|(Addr(Part)<<6)|(Addr(upper!=0)<<5)|
                             (Addr(lower!=0)<<4)|(Addr(upper)<<2)|lower;
}
constexpr Addr Low=permission_row(2,0), Both=permission_row(2,1), Upper=permission_row(0,1);
static_assert(Low==0x8052 && Both==0x8076 && Upper==0x8064);
static_assert(((Alias^A)&UINT64_C(0xffffffff))==0 && Alias!=A);

template<std::size_t N,class V> std::array<Word,N> words(const V& v) {
    std::array<Word,N> ret{};
    for(std::size_t i=0;i<N;++i)ret[i]=v[i];
    return ret;
}
template<std::size_t N,class V> void put_words(V& v,const std::array<Word,N>& a) {
    for(std::size_t i=0;i<N;++i)v[i]=a[i];
}
template<class V> void put_data(V& v,const Data& data) {
    for(unsigned i=0;i<data.size();++i) {
        v[2*i]=Word(data[i]);v[2*i+1]=Word(data[i]>>32);
    }
}
Data pattern(Addr seed) {
    Data ret{};
    for(unsigned i=0;i<ret.size();++i)
        ret[i]=seed^(UINT64_C(0x983e732c4dfe8021)*Addr(i+1))^(Addr(i)<<48);
    return ret;
}
const Data LowData=pattern(UINT64_C(0x27f1ec893a96c2d8));
const Data UpperData=pattern(UINT64_C(0xe82a46051ab26f93));

enum class Mode { Nominal, EarlyStorage, EarlyDirectory, WrongStorageSource, WrongSibling, LateBefore, LateAfter };
struct Expect {
    bool store_offer=false, dir_offer=false;
    int storage_paid=Absent, dir_paid=Absent;
    std::optional<Aop> result{};
    Data data{};
    bool ce=false;
};
struct Trial {
    const char* label;
    Req req;
    QBits packed{};
    Expect want;
    unsigned intake=Never, storage_offer=Never, storage_issue=Never, storage_payment=Never;
    unsigned dir_offer=Never, dir_issue=Never, dir_payment=Never, visible=Never, pay=Never;
    unsigned blocked=0, storage_held=0, dir_held=0, result_held=0;
    std::optional<ABits> held{};
};
struct Storage {
    unsigned status=0, op=0, id=0, node=0, die=0, part=0, mask=0, way=0;
    Addr addr=0;
    Data data{};
    bool dirty=false,ce=false,ue=false;
};
struct Dir {
    unsigned op=0,id=0,part=0,requester=0,mask=0,status=0,way=0,fault_way=0,syndrome=0;
    Addr addr=0,before=0,after=0;
    bool way_valid=false,verified=false,fault=false,ce=false,ue=false;
};
struct Counts {
    unsigned cycles=0,checks=0,core_take=0,core_pay=0,storage_take=0,storage_pay=0,dir_take=0,dir_pay=0;
    unsigned shared=0,acks=0,nacks=0,storage_holds=0,dir_holds=0,public_holds=0;
    unsigned preinit_hold=0,closed_hold=0,malformed_hold=0,late_before=0,late_after=0;
    unsigned early_at=Never,late_at=Never,last_dir_pay_at=Never,late_public_at=Never;
};

class Bench {
public:
    explicit Bench(VerilatedContext& ctx,Mode mode):d_(&ctx),mode_(mode) {
        d_.clk=0;d_.reset=1;d_.media_open=1;d_.storage_configuration_ok=1;d_.dir_configuration_ok=1;
        d_.dir_init_done=1;d_.storage_parked=d_.dir_parked=d_.storage_protocol_fault=0;
        d_.storage_cmd_ready=d_.dir_cmd_ready=d_.rsp_ready=0;
        for(unsigned i=0;i<4;++i)tick();
        d_.reset=0;eval();
        need(d_.configuration_ok&&d_.init_done&&!d_.parked&&!d_.protocol_fault,
             "actual direct coordinator has the wrong configured profile after reset");
    }
    void run();

private:
    VVX_l2_clean_paired_permission_coordinator d_;
    Mode mode_;
    Counts n_{};
    std::deque<Trial> trials_;
    Trial* offer_=nullptr;
    Trial* owner_=nullptr;
    std::optional<Storage> storage_{};
    std::optional<Dir> dir_{};
    unsigned next_id_=0xa0;
    bool rejected_storage_=false,rejected_dir_=false;

    void need(bool ok,const char* why) {
        ++n_.checks;
        if(!ok)throw std::runtime_error("c"+std::to_string(n_.cycles)+" "+
             (owner_?owner_->label:offer_?offer_->label:"idle")+": "+why);
    }
    void mark(unsigned& at,const char* reason) {
        need(at==Never,reason);at=n_.cycles;
    }
    bool prior(unsigned at) const { return at<n_.cycles; }
    bool public_valid() const {
        const auto raw=words<19>(d_.rsp_out);
        return p2_ref::unpack_coh_rsp(raw.data(),raw.size(),0).valid;
    }
    Trial& active() {
        need(owner_!=nullptr,"real outgoing command/receipt lacks an original accepted requester");
        return *owner_;
    }
    void drive() {
        put_words(d_.req_in,offer_?offer_->packed:QBits{});
        const auto s=storage_.value_or(Storage{});
        d_.storage_rsp_valid=storage_.has_value();d_.storage_rsp_status=s.status;d_.storage_rsp_op=s.op;
        d_.storage_rsp_id=s.id;d_.storage_rsp_src_node=s.node;d_.storage_rsp_src_die=s.die;
        d_.storage_rsp_addr=s.addr;d_.storage_rsp_partition=s.part;d_.storage_rsp_sector_mask=s.mask;
        d_.storage_rsp_way=s.way;put_data(d_.storage_rsp_data,s.data);
        d_.storage_rsp_dirty=s.dirty;d_.storage_rsp_ecc_ce=s.ce;d_.storage_rsp_ecc_ue=s.ue;
        const auto r=dir_.value_or(Dir{});
        d_.dir_rsp_valid=dir_.has_value();d_.dir_rsp_op=r.op;d_.dir_rsp_id=r.id;d_.dir_rsp_addr=r.addr;
        d_.dir_rsp_partition=r.part;d_.dir_rsp_requester=r.requester;d_.dir_rsp_sector_mask=r.mask;
        d_.dir_rsp_status=r.status;d_.dir_rsp_way_valid=r.way_valid;d_.dir_rsp_way=r.way;
        d_.dir_rsp_before_row=r.before;d_.dir_rsp_after_row=r.after;d_.dir_rsp_commit_verified=r.verified;
        d_.dir_rsp_fault_valid=r.fault;d_.dir_rsp_fault_way=r.fault_way;
        d_.dir_rsp_ecc_ce=r.ce;d_.dir_rsp_ecc_ue=r.ue;d_.dir_rsp_ecc_syndrome=r.syndrome;
    }
    void eval() { d_.clk=0;drive();d_.eval(); }
    void tick();
    void observe_requests();
    void observe_children();
    void observe_public();
    void step(unsigned n) { while(n--)tick(); }
    template<class F> void until(F condition,const char* reason) {
        for(unsigned i=0;i<80&&!condition();++i)tick();
        need(condition(),reason);
    }
    Trial& present(const char* label,Qop op,Addr at,unsigned actor,Expect expect,unsigned part=Part,unsigned mask=0) {
        need(!offer_&&next_id_<256,"overwriting an actually held original input");
        Req q;
        q.valid=true;q.op=op;q.addr=at;q.src_node=static_cast<std::uint8_t>(actor);q.src_die=0;
        q.txn_id=static_cast<std::uint8_t>(next_id_++);q.mig_part_id=static_cast<std::uint8_t>(part);
        q.sector_mask=static_cast<std::uint8_t>(mask?mask:1u<<((at>>6)&1));
        trials_.push_back(Trial{});
        auto& t=trials_.back();
        t.label=label;t.req=q;t.want=expect;
        p2_ref::pack_coh_req(t.packed.data(),t.packed.size(),0,t.req);
        offer_=&t;eval();return t;
    }
    Storage store_head(const Trial& t,unsigned status,const Data& data,bool ce=false) const {
        return {status,unsigned(GetS),t.req.txn_id,t.req.src_node,t.req.src_die,t.req.mig_part_id,
                t.req.sector_mask,StorWay,t.req.addr,data,false,ce,false};
    }
    Dir dir_head(const Trial& t,unsigned status,Addr before=0,Addr after=0) const {
        const bool row=status==Applied||status==Already;
        const bool ce=status==DirCe;
        return {t.req.op==GetS?Acquire:Release,t.req.txn_id,t.req.mig_part_id,t.req.src_node,t.req.sector_mask,
                status,row?DirWay:0u,ce?DirWay:0u,ce?7u:0u,t.req.addr,before,after,row,
                status==Applied,ce,ce,false};
    }

    void take_storage_command(Trial&,bool early=false);
    void take_dir_command(Trial&,bool early=false);
    void pay_storage(Trial&,Storage);
    void pay_dir(Trial&,Dir);
    void pay_public(Trial&,unsigned hold=Hold);
    void paired_read(Trial&,unsigned status,const Data&,unsigned outcome,Addr before,Addr after,bool ce=false);
    void malformed_wait(Trial&,bool storage);
    void good();
    void malformed();
    void late();
};

void Bench::observe_requests() {
    need(bool(d_.busy)==(owner_!=nullptr),"true core owner differs from previous actual capture");
    if(!offer_)return;
    need(words<21>(d_.req_in)==offer_->packed,"stalled original request changed on typed input pins");
    if(d_.req_ready) {
        need(!owner_&&!public_valid()&&d_.init_done&&d_.media_open&&!d_.parked,
             "new request reused old public payment edge or escaped real gates");
        owner_=offer_;offer_=nullptr;
        mark(owner_->intake,"accepted duplicate core request");++n_.core_take;
    } else ++offer_->blocked;
}

void Bench::observe_children() {
    need(!(d_.storage_cmd_valid&&d_.dir_cmd_valid)&&!(d_.storage_rsp_ready&&d_.dir_rsp_ready),
         "overlapping typed storage and authority work on the same accepted scope");
    if(d_.storage_cmd_valid) {
        auto& t=active();
        need(t.want.store_offer&&t.req.op==GetS&&prior(t.intake)&&t.storage_issue==Never&&t.dir_offer==Never&&
             d_.storage_cmd_op==unsigned(GetS)&&d_.storage_cmd_id==t.req.txn_id&&
             d_.storage_cmd_src_node==t.req.src_node&&d_.storage_cmd_src_die==t.req.src_die&&
             d_.storage_cmd_addr==t.req.addr&&d_.storage_cmd_partition==t.req.mig_part_id&&
             d_.storage_cmd_sector_mask==t.req.sector_mask&&words<16>(d_.storage_cmd_data)==std::array<Word,16>{}&&
             d_.storage_cmd_repl_way==StorWay&&!d_.storage_cmd_putm_authorized,
             "storage offer changed original requester/full address/half/part or began unrelated write authority");
        if(t.storage_offer==Never)mark(t.storage_offer,"duplicate storage first offer");
        if(d_.storage_cmd_ready){mark(t.storage_issue,"duplicate storage command acceptance");++n_.storage_take;}
        else {++t.storage_held;++n_.storage_holds;}
    } else if(owner_&&owner_->storage_offer!=Never&&owner_->storage_issue==Never) {
        need(false,"already visible storage offer retracted before its true acceptance");
    }
    if(d_.storage_rsp_ready) {
        auto& t=active();
        need(storage_&&prior(t.storage_issue)&&t.want.storage_paid==int(storage_->status)&&
             !rejected_storage_&&!d_.storage_cmd_valid,
             "unowned/early/wrong-identity storage reply falsely paid");
        mark(t.storage_payment,"paid storage twice");
        ++n_.storage_pay;storage_.reset();
    }
    if(d_.dir_cmd_valid) {
        auto& t=active();
        need(t.want.dir_offer&&prior(t.intake)&&t.dir_issue==Never&&
             (t.req.op!=GetS||prior(t.storage_payment))&&
             (t.req.op!=PutS||(t.storage_issue==Never&&t.storage_payment==Never))&&
             d_.dir_cmd_op==(t.req.op==GetS?Acquire:Release)&&d_.dir_cmd_id==t.req.txn_id&&
             d_.dir_cmd_addr==t.req.addr&&d_.dir_cmd_partition==t.req.mig_part_id&&
             d_.dir_cmd_requester==t.req.src_node&&d_.dir_cmd_sector_mask==t.req.sector_mask,
             "authority command lost full identity or issued without paid GETS/isolated PUTS");
        if(t.dir_offer==Never)mark(t.dir_offer,"duplicate directory first offer");
        if(d_.dir_cmd_ready){mark(t.dir_issue,"duplicate directory command acceptance");++n_.dir_take;}
        else {++t.dir_held;++n_.dir_holds;}
    } else if(owner_&&owner_->dir_offer!=Never&&owner_->dir_issue==Never) {
        need(false,"already visible directory offer retracted before its true acceptance");
    }
    if(d_.dir_rsp_ready) {
        auto& t=active();
        need(dir_&&prior(t.dir_issue)&&t.want.dir_paid==int(dir_->status)&&
             !rejected_dir_&&!d_.dir_cmd_valid,
             "unowned/early/malformed permission receipt falsely paid");
        mark(t.dir_payment,"paid directory twice");
        ++n_.dir_pay;n_.last_dir_pay_at=n_.cycles;dir_.reset();
    }
}

void Bench::observe_public() {
    const auto raw=words<19>(d_.rsp_out);
    const auto observed=p2_ref::unpack_coh_rsp(raw.data(),raw.size(),0);
    if(!observed.valid) {
        need(raw==ABits{}&&(!owner_||!owner_->held)&&
             !d_.rsp_storage_paid&&!d_.rsp_storage_status&&!d_.rsp_dir_paid&&!d_.rsp_dir_status,
             "registered public receipt withdrew or claimed child evidence outside VALID");
        return;
    }
    auto& t=active();
    need(t.want.result.has_value()&&prior(t.intake)&&t.pay==Never&&!d_.req_ready&&!d_.storage_cmd_valid&&!d_.dir_cmd_valid,
         "unexpected public terminal without an earned current result");
    const bool store=t.want.storage_paid!=Absent, perm=t.want.dir_paid!=Absent;
    need(bool(d_.rsp_storage_paid)==store&&d_.rsp_storage_status==(store?unsigned(t.want.storage_paid):0u)&&
         bool(d_.rsp_dir_paid)==perm&&d_.rsp_dir_status==(perm?unsigned(t.want.dir_paid):0u)&&
         (store?prior(t.storage_payment):t.storage_payment==Never)&&
         (perm?prior(t.dir_payment):t.dir_payment==Never),
         "held public receipt conflated zero status, presented head, or genuine child payment");
    if(perm&&(t.want.dir_paid==Applied||t.want.dir_paid==Already))
        need(t.dir_payment+1<n_.cycles,"public success or veto escaped the distinct FINALIZE edge");
    Rsp expect;
    expect.valid=true;expect.txn_id=t.req.txn_id;expect.src_node=Home;expect.dst_node=t.req.src_node;
    expect.rsp_op=*t.want.result;expect.grant_state=expect.rsp_op==Shared?Grant::MOESI_S:Grant::MOESI_I;
    expect.addr=t.req.addr;expect.sector_mask=t.req.sector_mask;expect.data=t.want.data;expect.ecc_ce=t.want.ce;
    ABits packed{};
    p2_ref::pack_coh_rsp(packed.data(),packed.size(),0,expect);
    need(raw==packed,"outward complete byte address/source/destination/type/data/ECC differs from original owed result");
    if(t.held)need(raw==*t.held,"already offered full public result changed while held");
    else {t.held=raw;mark(t.visible,"duplicate first public offer");}
    if(d_.rsp_ready) {
        need(t.result_held>0&&prior(t.visible),"public pay did not consume the separately observed held terminal");
        mark(t.pay,"paid public response twice");
        ++n_.core_pay;n_.shared+=unsigned(expect.rsp_op==Shared);
        n_.acks+=unsigned(expect.rsp_op==Ack);n_.nacks+=unsigned(expect.rsp_op==Nack);
        t.held.reset();owner_=nullptr;
    } else {++t.result_held;++n_.public_holds;}
}

void Bench::tick() {
    eval();
    if(!d_.reset) {
        need(n_.cycles<1000&&d_.configuration_ok,"bounded direct coordinator clock/profile changed");
        observe_requests();observe_children();observe_public();
    }
    d_.clk=1;d_.eval();
    ++n_.cycles;eval();
}

void Bench::take_storage_command(Trial& t,bool early) {
    until([&]{return d_.storage_cmd_valid; },"actual owed storage command did not offer");
    step(Hold);
    need(t.storage_offer!=Never&&t.storage_issue==Never&&t.storage_held==Hold&&
         !d_.dir_cmd_valid&&!d_.storage_rsp_ready&&!public_valid(),"storage hold spent or minted younger permission");
    if(early) {
        storage_=store_head(t,ReadFilled,LowData);rejected_storage_=true;
        n_.early_at=n_.cycles;
    }
    d_.storage_cmd_ready=1;eval();
    need(d_.storage_cmd_valid&&!d_.storage_rsp_ready,
         "early exact storage result became payable on actual same-edge command acceptance");
    tick();
    d_.storage_cmd_ready=0;eval();
    need(prior(t.storage_issue)&&t.storage_payment==Never&&!d_.dir_cmd_valid&&!public_valid(),
         "original storage request did not take or minted same-edge return/permission");
}

void Bench::take_dir_command(Trial& t,bool early) {
    until([&]{return d_.dir_cmd_valid; },"actual owed permission command did not offer");
    step(Hold);
    need(t.dir_offer!=Never&&t.dir_issue==Never&&t.dir_held==Hold&&
         !d_.dir_rsp_ready&&!public_valid(),"authority hold spent unowned credit");
    if(early) {
        dir_=dir_head(t,Applied,0,Low);rejected_dir_=true;
        n_.early_at=n_.cycles;
    }
    d_.dir_cmd_ready=1;eval();
    need(d_.dir_cmd_valid&&!d_.dir_rsp_ready,
         "early exact authority result became payable on actual same-edge command acceptance");
    tick();
    d_.dir_cmd_ready=0;eval();
    need(prior(t.dir_issue)&&t.dir_payment==Never&&!public_valid(),
         "original permission request did not take or minted same-edge return/public authority");
}

void Bench::pay_storage(Trial& t,Storage head) {
    need(!storage_&&prior(t.storage_issue)&&t.storage_payment==Never,"fixture tried to pay unowned storage");
    for(unsigned i=0;i<Hold;++i) {
        need(!d_.storage_rsp_ready&&!d_.dir_cmd_valid&&!public_valid(),
             "unpaid storage gave early metadata/public or fabricated ready");
        tick();
    }
    storage_=head;eval();
    need(d_.storage_rsp_ready&&!d_.dir_cmd_valid&&!public_valid(),
         "exact owned storage result did not prospectively match its older debt");
    tick();
    need(!storage_&&prior(t.storage_payment)&&t.dir_issue==Never,
         "exact modeled owned storage result did not truly pay or consumed younger debt");
}

void Bench::pay_dir(Trial& t,Dir head) {
    need(!dir_&&prior(t.dir_issue)&&t.dir_payment==Never,"fixture tried to pay unowned authority");
    for(unsigned i=0;i<Hold;++i) {
        need(!d_.dir_rsp_ready&&!public_valid(),"unpaid permission authorized new DATA_S/WB_ACK");
        tick();
    }
    dir_=head;eval();
    need(d_.dir_rsp_ready&&!public_valid(),"exact owned P132 receipt did not prospectively match or public was early");
    tick();
    need(!dir_&&prior(t.dir_payment),"exact modeled owned permission receipt did not truly pay");
    if(head.status==Applied||head.status==Already)
        need(!public_valid()&&n_.cycles==t.dir_payment+1,
             "public result escaped before the registered distinct FINALIZE cut");
}

void Bench::pay_public(Trial& t,unsigned hold) {
    until([&]{return public_valid();},"true held outward result never exposed");
    for(unsigned i=0;i<hold;++i) {
        need(public_valid()&&!d_.rsp_ready&&!d_.req_ready,"genuine held outward result lost ownership");
        tick();
    }
    need(t.held.has_value()&&t.pay==Never&&!d_.rsp_ready,"fixture tried to repay unowned outward terminal");
    d_.rsp_ready=1;eval();tick();
    d_.rsp_ready=0;eval();
    need(t.pay!=Never&&!owner_&&!public_valid(),"true original outward payment did not complete");
}

void Bench::paired_read(Trial& t,unsigned status,const Data& data,unsigned outcome,Addr before,Addr after,bool ce) {
    take_storage_command(t);
    pay_storage(t,store_head(t,status,data,ce));
    take_dir_command(t);
    pay_dir(t,dir_head(t,outcome,before,after));
}

void Bench::good() {
    d_.media_open=0;d_.dir_init_done=0;eval();
    auto& lower=present("closed then eligible crossed lower acquire",GetS,A,1,
                        {true,true,ReadFilled,Applied,Shared,LowData,false});
    for(unsigned i=0;i<Hold;++i) {
        need(!d_.init_done&&!d_.req_ready&&!d_.storage_cmd_valid&&!d_.dir_cmd_valid&&!public_valid(),
             "not-yet-initialized permission engine admitted a real core/child transaction");
        ++n_.preinit_hold;tick();
    }
    d_.dir_init_done=1;eval();
    for(unsigned i=0;i<Hold;++i) {
        need(d_.init_done&&!d_.media_open&&!d_.req_ready&&!d_.storage_cmd_valid&&!d_.dir_cmd_valid&&!public_valid(),
             "closed physical profile admitted a real core/child transaction");
        ++n_.closed_hold;tick();
    }
    d_.media_open=1;eval();
    paired_read(lower,ReadFilled,LowData,Applied,0,Low);
    until([&]{return public_valid();},"first lower clean result missing after paid permission");
    auto& upper=present("upper acquire waits for actual previous public payment",GetS,U,0,
                        {true,true,ReadFilled,Applied,Shared,UpperData,false});
    pay_public(lower);
    need(upper.intake==Never&&upper.blocked==Hold+1&&offer_==&upper,
         "younger original core request escaped older real public pay edge");
    paired_read(upper,ReadFilled,UpperData,Applied,Low,Both);pay_public(upper);
    need(lower.pay<upper.intake,"paired clean acquisition overlapped the older outward owner");

    auto& warm=present("typed warm data CE and genuine unchanged ALREADY authority",GetS,A,1,
                       {true,true,ReadHit,Already,Shared,LowData,true});
    paired_read(warm,ReadHit,LowData,Already,Both,Both,true);pay_public(warm);

    auto& wrong=present("upper release by lower-only reader",PutS,U,1,{false,true,Absent,NotReader,Nack});
    take_dir_command(wrong);pay_dir(wrong,dir_head(wrong,NotReader));pay_public(wrong);
    auto& release=present("proper lower-only release, preserve upper reader",PutS,A,1,{false,true,Absent,Applied,Ack});
    take_dir_command(release);pay_dir(release,dir_head(release,Applied,Both,Upper));pay_public(release);
    auto& last=present("proper last upper release of same exact modeled line",PutS,U,0,{false,true,Absent,Applied,Ack});
    take_dir_command(last);pay_dir(last,dir_head(last,Applied,Upper,0));pay_public(last);

    const Expect local{false,false,Absent,Absent,Nack};
    pay_public(present("malformed lower address with upper sector mask",GetS,A,1,local,Part,2));
    pay_public(present("foreign partition with otherwise routeable actor",PutS,A,1,local,6));
    pay_public(present("full 48-bit alias preserves low32 but lies outside grant",GetS,Alias,1,local));

    auto& media=present("paid typed media failure no directory operation",GetS,A,1,
                        {true,false,StorageMedia,Absent,Nack});
    take_storage_command(media);pay_storage(media,store_head(media,StorageMedia,{}));pay_public(media);
    auto& ce=present("paid directory CE denial isn't a malformed head or public ECC grant",GetS,A,1,
                     {true,true,ReadHit,DirCe,Nack});
    paired_read(ce,ReadHit,LowData,DirCe,0,0);pay_public(ce);

    need(n_.core_take==11&&n_.core_pay==11&&n_.storage_take==5&&n_.storage_pay==5&&
         n_.dir_take==7&&n_.dir_pay==7&&n_.shared==3&&n_.acks==2&&n_.nacks==6&&
         n_.preinit_hold==Hold&&n_.closed_hold==Hold&&n_.storage_holds==5*Hold&&n_.dir_holds==7*Hold&&
         !d_.protocol_fault&&!d_.parked&&!owner_&&!offer_,
         "nominal paid data/authority/result or local/metadata-only/error distinctions did not reconcile");
}

void Bench::malformed_wait(Trial& t,bool storage) {
    auto& blocked=present("valid unrelated original contender cannot bypass parked owned debt",GetS,U,0,
                           {true,true,ReadFilled,Applied,Shared,UpperData,false});
    for(unsigned i=0;i<Hold;++i) {
        need(owner_==&t&&offer_==&blocked&&blocked.intake==Never&&!d_.req_ready&&!public_valid()&&
             !d_.storage_cmd_valid&&!d_.dir_cmd_valid&&!d_.storage_rsp_ready&&!d_.dir_rsp_ready&&
             d_.protocol_fault&&d_.parked&&d_.busy&&
             (storage?storage_.has_value():dir_.has_value()),
             "malformed exact held head was drained, promoted to response, or reused after actual command");
        ++n_.malformed_hold;tick();
    }
}

void Bench::malformed() {
    const bool bad_store=mode_==Mode::EarlyStorage||mode_==Mode::WrongStorageSource;
    auto& victim=present("independent actual owned transfer and intentionally refused child head",GetS,A,1,
                         {true,!bad_store,bad_store?Absent:int(ReadFilled),Absent,std::nullopt});
    take_storage_command(victim,mode_==Mode::EarlyStorage);
    if(mode_==Mode::WrongStorageSource) {
        auto wrong=store_head(victim,ReadFilled,LowData);
        wrong.node=Home; // Deliberate wrong physical-home echo instead of original crossed requester 1.
        storage_=wrong;rejected_storage_=true;n_.early_at=n_.cycles;eval();
        need(!d_.storage_rsp_ready&&d_.protocol_fault,"typed responder confused physical home and original requester");
        tick();
    }
    if(!bad_store) {
        pay_storage(victim,store_head(victim,ReadFilled,LowData));
        take_dir_command(victim,mode_==Mode::EarlyDirectory);
        if(mode_==Mode::WrongSibling) {
            need(Upper!=0&&Both!=Low,"sibling discriminator did not begin from distinct live rows");
            // Exact verified selected addition, but illegal removal of the old upper reader.
            dir_=dir_head(victim,Applied,Upper,Low);
            rejected_dir_=true;n_.early_at=n_.cycles;eval();
            need(!d_.dir_rsp_ready&&d_.protocol_fault,"verified selected bit was accepted while sibling authority was lost");
            tick();
        }
    }
    malformed_wait(victim,bad_store);
    need(n_.core_take==1&&!n_.core_pay&&n_.storage_take==1&&n_.storage_pay==unsigned(!bad_store)&&
         n_.dir_take==unsigned(!bad_store)&&!n_.dir_pay&&!n_.shared&&!n_.acks&&!n_.nacks&&
         n_.malformed_hold==Hold&&n_.early_at!=Never&&
         ((mode_==Mode::EarlyStorage||mode_==Mode::EarlyDirectory)?
             n_.early_at==(bad_store?victim.storage_issue:victim.dir_issue):
             n_.early_at>(bad_store?victim.storage_issue:victim.dir_issue)),
         "wrong/early immutable head did not retain exactly its real older unpaid debt");
}

void Bench::late() {
    const bool before=mode_==Mode::LateBefore;
    auto& t=present("both original typed debts paid before independent hard fault",GetS,A,1,
                    {true,true,ReadFilled,Applied,before?Nack:Shared,before?Data{}:LowData,false});
    paired_read(t,ReadFilled,LowData,Applied,0,Low);
    need(n_.last_dir_pay_at==t.dir_payment&&prior(t.dir_payment)&&!public_valid()&&
         !d_.storage_protocol_fault&&!d_.protocol_fault&&!d_.parked,
         "fixture did not reach real separately paid directory before FINALIZE");
    if(before) {
        need(n_.cycles==t.dir_payment+1,"late-before stimulus missed exact pre-edge FINALIZE window");
        ++n_.late_before;
    } else {
        until([&]{return public_valid();},"late-after control lacked an actually offered clean DATA_S");
        tick(); // Record real, unaccepted old successful public tuple, not a prediction.
        need(prior(t.visible)&&t.held&&t.pay==Never&&!d_.rsp_ready&&!d_.protocol_fault,
             "late-after control did not first withhold an irrevocably exposed successful result");
        ++n_.late_after;
    }
    n_.late_at=n_.cycles;
    d_.storage_protocol_fault=1;eval();
    need(d_.protocol_fault&&d_.parked&&!d_.req_ready&&public_valid()==!before&&
         !d_.storage_cmd_valid&&!d_.dir_cmd_valid&&!d_.storage_rsp_ready&&!d_.dir_rsp_ready,
         "only late hard gate did not suppress fresh authority or incorrectly retracted existing valid");
    pay_public(t);
    n_.late_public_at=t.visible;
    d_.storage_protocol_fault=0;eval();

    auto& next=present("sticky failed old scope refuses separately valid next request",GetS,U,0,
                       {true,true,ReadFilled,Applied,Shared,UpperData,false});
    for(unsigned i=0;i<Hold;++i) {
        need(d_.protocol_fault&&d_.parked&&!d_.req_ready&&!public_valid()&&
             !d_.storage_cmd_valid&&!d_.dir_cmd_valid&&next.intake==Never,
             "late hard fault granted fresh transfer after authentic old pay");
        tick();
    }
    need(n_.core_take==1&&n_.core_pay==1&&n_.storage_take==1&&n_.storage_pay==1&&n_.dir_take==1&&n_.dir_pay==1&&
         n_.shared==unsigned(!before)&&n_.nacks==unsigned(before)&&!n_.acks&&next.blocked==Hold&&
         (before?(n_.late_at+1==t.visible):(t.visible<n_.late_at))&&t.pay>t.visible,
         "late prepublication veto or irrevocable old public result did not reconcile");
}

void Bench::run() {
    if(mode_==Mode::Nominal)good();
    else if(mode_==Mode::LateBefore||mode_==Mode::LateAfter)late();
    else malformed();
    const char* name=mode_==Mode::Nominal?"nominal":mode_==Mode::EarlyStorage?"early_storage":
        mode_==Mode::EarlyDirectory?"early_directory":mode_==Mode::WrongStorageSource?"wrong_storage_source":
        mode_==Mode::WrongSibling?"wrong_sibling":mode_==Mode::LateBefore?"late_before_success":"late_after_success";
    const auto at=[](unsigned c){return c==Never?0u:c;};
    std::cout<<"PASS l2_clean_paired_permission_coordinator_"<<name
             <<" checks="<<n_.checks<<" cycles="<<n_.cycles<<" core_take="<<n_.core_take<<" core_pay="<<n_.core_pay
             <<" storage_take="<<n_.storage_take<<" storage_pay="<<n_.storage_pay<<" dir_take="<<n_.dir_take<<" dir_pay="<<n_.dir_pay
             <<" shared="<<n_.shared<<" ack="<<n_.acks<<" nack="<<n_.nacks
             <<" storage_hold="<<n_.storage_holds<<" dir_hold="<<n_.dir_holds<<" public_hold="<<n_.public_holds
             <<" preinit_hold="<<n_.preinit_hold<<" closed_hold="<<n_.closed_hold<<" refused_bad_head="<<n_.malformed_hold
             <<" bad_offer_at="<<at(n_.early_at)<<" last_dir_pay_at="<<at(n_.last_dir_pay_at)
             <<" late_before="<<n_.late_before<<" late_after="<<n_.late_after<<" late_hard_at="<<at(n_.late_at)
             <<" first_late_public_at="<<at(n_.late_public_at)
             <<" parked="<<unsigned(d_.parked)<<" protocol_fault="<<unsigned(d_.protocol_fault)<<'\n';
    d_.final();
}
} // namespace

int main(int argc,char** argv) {
    Mode mode=Mode::Nominal;
    if(argc==2) {
        const std::string arg=argv[1];
        if(arg=="--early-storage")mode=Mode::EarlyStorage;
        else if(arg=="--early-directory")mode=Mode::EarlyDirectory;
        else if(arg=="--wrong-storage-source")mode=Mode::WrongStorageSource;
        else if(arg=="--wrong-sibling")mode=Mode::WrongSibling;
        else if(arg=="--late-before-success")mode=Mode::LateBefore;
        else if(arg=="--late-after-success")mode=Mode::LateAfter;
        else {std::cerr<<"unknown coordinator fixture mode "<<arg<<'\n';return 2;}
    } else if(argc!=1)return 2;
    try {
        VerilatedContext context;context.commandArgs(argc,argv);
        Bench fixture(context,mode);fixture.run();return 0;
    } catch(const std::exception& e) {
        std::cerr<<"FAIL l2_clean_paired_permission_coordinator "<<e.what()<<'\n';return 1;
    }
}

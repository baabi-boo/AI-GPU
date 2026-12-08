// SPDX-License-Identifier: Apache-2.0
// One frozen WB producer, one posted owner and two real P97 typed slots.
// Media completions are supplied only for the actual accepted physical CAS.
#include "Vtb_l2_p2_guarded_posted_write_owner_top.h"
#include "verilated.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte=std::uint8_t;
using Wide=std::uint64_t;
using Beat=std::array<Byte,64>;
using Code=std::array<Byte,72>;
constexpr unsigned lanes=4, rs_format=1, peer_part=1, write_part=6, shared_id=0xa6;
constexpr unsigned READ=0,WRITE=1,CLEAN_ACK=0,LOGICAL_NOOP=1,BACKING_ERROR=2,LOCAL_REJECT=3;
constexpr Wide A_addr=0xffffffc0ULL,B_addr=0xffffff80ULL,C_addr=0xffffff40ULL,D_addr=0xffffff00ULL,peer_addr=0x2000;
constexpr Wide alias=0x1ffffff80ULL, full=~Wide(0), partial_mask=0x8500020001200409ULL;
constexpr bool bit(Wide x,unsigned i){return (x>>i)&1u;}
constexpr unsigned stripe(Wide a){return unsigned((a>>6)&3u);}
constexpr unsigned local(Wide a){return unsigned(a>>8);}
static_assert(stripe(A_addr)==3&&stripe(B_addr)==2&&stripe(C_addr)==1&&stripe(D_addr)==0&&local(A_addr)==0xffffff);
static_assert(A_addr+64==0x100000000ULL&&(alias&0xffffffffULL)==B_addr&&stripe(peer_addr)==0);
static_assert(partial_mask&&partial_mask!=full&&bit(partial_mask,63)&&!bit(partial_mask,62));

enum Mode { Posted, Typed, Wrong };
enum Job : unsigned { A, B, C, D, Patch, Zero, Bad, ParkedOffer, Jobs };
struct Packet {Wide addr;unsigned id;Wide strobe;unsigned status;};
constexpr std::array<Packet,Jobs> packet{{
    {A_addr,shared_id,full,CLEAN_ACK},{B_addr,0x31,full,CLEAN_ACK},
    {C_addr,0x32,full,BACKING_ERROR},{D_addr,0x33,full,CLEAN_ACK},
    {B_addr,0x51,partial_mask,CLEAN_ACK},{B_addr,0x52,0,LOGICAL_NOOP},
    {alias,0x53,full,LOCAL_REJECT},{D_addr,0x54,full,CLEAN_ACK},
}};
enum Image : unsigned { ImgA,ImgB,ImgC,ImgD,ImgPeer,Images };
constexpr std::array<Wide,Images> addr{A_addr,B_addr,C_addr,D_addr,peer_addr};
enum Event : unsigned { WriteA,WriteB,WriteC,ReadPeer,ReadOld,WriteMerged,Events };
struct Operation {Image img;Job owner;bool write,failed;};
constexpr std::array<Operation,Events> op{{
    {ImgA,A,true,false},{ImgB,B,true,false},{ImgC,C,true,true},
    {ImgPeer,Jobs,false,false},{ImgB,Patch,false,false},{ImgB,Patch,true,false},
}};
constexpr std::array<Event,lanes> wb_order{ReadPeer,WriteC,WriteB,WriteA};
enum Phy : unsigned {Act,Pre,Rd,Wr,Ref};

template<std::size_t N,class T> std::array<Byte,N> unpack(const T& p) {
    std::array<Byte,N> out{};
    for(unsigned i=0;i<N;++i)out[i]=Byte(p[i/4]>>(8*(i%4)));
    return out;
}
template<class T,std::size_t N> void pack(T& p,const std::array<Byte,N>& a) {
    static_assert(N%4==0);
    for(unsigned w=0;w<N/4;++w) {
        std::uint32_t value=0;
        for(unsigned j=0;j<4;++j)value|=std::uint32_t(a[4*w+j])<<(8*j);
        p[w]=value;
    }
}

// The GF(256) parity calculation solves independent syndrome equations on
// the alternating byte lanes, as in the P82 oracle. It does not share the
// DUT's encoding recurrence or feed back the DUT's observed codewords.
Byte mul(Byte a,Byte b) {
    unsigned x=a,y=b,out=0;
    while(y) {if(y&1)out^=x;y>>=1;x<<=1;if(x&256)x^=0x11d;}
    return Byte(out);
}
Byte power(Byte a,unsigned e) {
    Byte out=1;
    while(e) {if(e&1)out=mul(out,a);a=mul(a,a);e>>=1;}
    return out;
}
Code encode(const Beat& data) {
    Code out{};
    std::copy(data.begin(),data.end(),out.begin());
    for(unsigned i=0;i<2;++i) {
        std::array<std::array<Byte,5>,4> aug{};
        for(unsigned r=0;r<4;++r) {
            const Byte root=power(2,r+1);
            for(unsigned s=0;s<32;++s) aug[r][4]^=mul(data[2*s+i],power(root,35-s));
            for(unsigned k=0;k<4;++k) aug[r][k]=power(root,3-k);
        }
        for(unsigned col=0;col<4;++col) {
            unsigned pivot=col;
            while(pivot<4&&!aug[pivot][col])++pivot;
            if(pivot==4)throw std::logic_error("singular independent RS1 parity oracle");
            std::swap(aug[col],aug[pivot]);
            const Byte inv=power(aug[col][col],254);
            for(unsigned k=0;k<5;++k)aug[col][k]=mul(aug[col][k],inv);
            for(unsigned row=0;row<4;++row)if(row!=col) {
                const Byte scale=aug[row][col];
                for(unsigned k=0;k<5;++k)aug[row][k]^=mul(scale,aug[col][k]);
            }
        }
        for(unsigned k=0;k<4;++k)out[64+2*k+i]=aug[k][4];
    }
    return out;
}
Beat pattern(unsigned seed) {
    Beat out{};
    std::uint32_t x=0xb197d32du^seed;
    for(auto& b:out){x^=x<<13;x^=x>>17;x^=x<<5;b=Byte(x>>11);}
    return out;
}

struct Audit {
    unsigned id=0;
    Wide addr=0;
    unsigned part=0;
    Wide strobe=0;
    unsigned status=0;
    bool operator==(const Audit&) const=default;
};
struct PeerHead {
    unsigned id=0;
    Wide addr=0;
    Beat value{};
    bool err=false,poison=false;
    bool operator==(const PeerHead&) const=default;
};
struct Ticket {
    bool queued=false,booked=false,typed_req=false,escrow=false,guard=false,fg_rsp=false,typed_rsp=false,audited=false;
    unsigned escrow_at=0;
};
struct Flight {
    Event event=Events;
    unsigned native_tag=0;
    std::optional<unsigned> token;
    unsigned due=0;
    bool paid=false;
    Code snapshot{};
};
struct Cas {unsigned token;Code code;};
struct Edge {
    bool format=false,peer_take=false,peer_escrow=false,peer_guard=false,peer_fg=false,peer_pay=false;
    std::optional<Job> fifo_push,fifo_pop,capture,mem_req,fg_req,lane_take,fg_rsp,mem_rsp,audit_take;
    std::optional<Audit> audit;
    std::optional<PeerHead> peer;
    std::array<std::optional<Flight>,lanes> native{};
    std::array<std::optional<Cas>,lanes> cas{};
    std::array<std::optional<Event>,lanes> phy_pay{},native_pay{};
    std::array<std::optional<unsigned>,lanes> act_bank{},act_row{},pre_bank{};
    std::array<bool,lanes> ref{};
};

class Bench {
    Vtb_l2_p2_guarded_posted_write_owner_top d;
    const Mode mode;
    const char* phase="reset";
    unsigned cycle=0,checks=0,formats=0;
    unsigned wb_in=0,wb_out=0,owner_takes=0,lower_takes=0,lower_returns=0,audits=0;
    unsigned ack_good=0,ack_error=0,ack_noop=0,ack_local=0;
    unsigned phy_reads=0,phy_writes=0,phy_pays=0,phy_errors=0,native_pays=0,guard_takes=0,fg_takes=0,fg_returns=0;
    unsigned peer_offer_wait=0,peer_taken=0,peer_retired=0,peer_hold=0,peer_early=0,peer_escrow_at=0;
    unsigned a_physical_hold=0,c_physical_hold=0,patch_physical_hold=0;
    unsigned a_audit_hold=0,c_audit_hold=0,full_pending=0,full_turnover=0,post_park_hold=0,cold_full_hold=0;
    bool release_a=false,release_c=false,release_patch=false,peer_offer=false;
    bool peer_escrow=false,peer_guarded=false,peer_fg_paid=false;
    std::optional<Job> enq,direct,owner;
    std::deque<Job> fifo;
    std::optional<Audit> held;
    std::optional<PeerHead> held_peer;
    std::array<Ticket,Jobs> st{};
    std::array<bool,Events> native_booked{},cas_seen{},phys_paid{},native_paid{};
    std::array<std::optional<Flight>,lanes> flight{};
    std::array<std::array<std::optional<unsigned>,8>,lanes> rows{};
    std::array<unsigned,lanes> cursor{},refs{};
    std::array<Beat,Images> init_value{};
    std::array<Code,Images> backing{},initial{};
    std::array<Beat,Jobs> data{};
    std::array<Code,Jobs> encoded{};
    Beat merged{};
    Code merged_code{};

    void need(bool ok,const char* msg) {
        ++checks;
        if(!ok)throw std::runtime_error("cycle="+std::to_string(cycle)+" phase="+phase+" "+msg);
    }
    template<class P> void until(P ok,const char* msg) {
        for(unsigned n=0;n<1600&&!ok();++n)tick();
        need(ok(),msg);
    }
    void step(unsigned n){while(n--)tick();}
    bool owes(Event x) const {
        const auto& f=flight[stripe(addr[op[x].img])];
        return f&&f->event==x&&f->token&&!f->paid;
    }
    bool a_owed() const {return owes(WriteA)&&!release_a;}
    bool c_owed() const {return owes(WriteC)&&!release_c;}
    bool patch_owed() const {return owes(WriteMerged)&&!release_patch;}
    static Event terminal(Job j) {
        switch(j) {
            case A:return WriteA;
            case B:return WriteB;
            case C:return WriteC;
            case Patch:return WriteMerged;
            default:return Events;
        }
    }
    Event next_native(unsigned l) const {
        if(mode==Posted)return cursor[l]==0?wb_order[l]:Events;
        if(mode==Typed&&l==stripe(B_addr))return cursor[l]==0?ReadOld:cursor[l]==1?WriteMerged:Events;
        return Events;
    }
    void seed() {
        Beat anchor{};
        for(unsigned i=0;i<64;++i)anchor[i]=Byte(i);
        const std::array<Byte,8> parity{0xa9,0xdc,0x83,0xc2,0x20,0x87,0x5d,0x8b};
        const auto known=encode(anchor);
        need(std::equal(parity.begin(),parity.end(),known.begin()+64),"independent RS1 parity anchor mismatch");
        for(unsigned i=0;i<Images;++i){init_value[i]=pattern(0x31+17*i);initial[i]=encode(init_value[i]);}
        backing=initial;
        for(unsigned j=0;j<Jobs;++j){data[j]=pattern(0xba+13*j);encoded[j]=encode(data[j]);}
        for(unsigned i=0;i<64;++i){
            data[Patch][i]=init_value[ImgB][i]^Byte(1+(29*i+11)%255);
            merged[i]=bit(partial_mask,i)?data[Patch][i]:init_value[ImgB][i];
            data[Zero][i]=merged[i]^0xff;
            need(((merged[i]!=init_value[ImgB][i])==bit(partial_mask,i))&&data[Zero][i]!=merged[i],
                 "masked write/zero-mask did not use independent differing byte canaries");
        }
        merged_code=encode(merged);
        for(unsigned i=0;i<4;++i)need(encoded[i]!=initial[i],"posted old and new media canaries alias");
        need(merged_code!=initial[ImgB]&&merged_code!=encode(data[Patch]),"partial expected code lost preserved strobes");
    }
    Beat native_data(Event x) const {
        if(!op[x].write)return {};
        return x==WriteMerged?merged:data[op[x].owner];
    }
    Code write_code(Event x) const {return x==WriteMerged?merged_code:encoded[op[x].owner];}
    void drive_phy() {
        d.phy_cmd_ready=15;d.phy_cpl_valid=d.phy_cpl_write=d.phy_cpl_error=0;
        for(unsigned l=0;l<lanes;++l) {
            d.phy_cpl_token[l]=0;pack(d.phy_cpl_rcode[l],Code{});
            const auto& f=flight[l];
            if(!f||!f->token||f->paid||f->due>cycle||
               (f->event==WriteA&&!release_a)||(f->event==WriteC&&!release_c)||
               (f->event==WriteMerged&&!release_patch))continue;
            const auto& o=op[f->event];
            d.phy_cpl_valid|=1u<<l;d.phy_cpl_token[l]=*f->token;
            if(o.write)d.phy_cpl_write|=1u<<l;
            if(o.failed)d.phy_cpl_error|=1u<<l;
            if(!o.write)pack(d.phy_cpl_rcode[l],f->snapshot);
        }
    }
    void header(Edge& e) {
        need(bool(d.use_direct)==(mode==Typed)&&d.windows_ok&&d.profile_ok&&!d.protocol_fault&&
             !d.slice_protocol_fault&&!d.slice_parked&&!d.refresh_overdue&&!d.phy_protocol_fault&&
             !d.guard_protocol_fault&&!d.lane_guard_protocol_fault&&!d.router_protocol_fault&&
             !d.span_protocol_fault&&!d.patrol_protocol_fault,"unexpected observed mode, window, owner or PHY diagnostic");
        need(d.storage_format==rs_format&&bool(d.media_open)==(formats==1&&mode!=Wrong)&&
             bool(d.media_format_fault)==(formats==1&&mode==Wrong)&&bool(d.media_format_ready)==!formats&&
             bool(d.format_take)==bool(d.media_format_valid&&d.media_format_ready),
             "real registered first format changed or opened too early");
        e.format=d.format_take;
        if(e.format)need(!formats&&!d.media_open&&d.media_format==(mode==Wrong?0u:rs_format),"wrong actual declaration edge");
        need(!d.span_busy&&!d.span_take&&!d.span_rsp_valid&&!d.child_run_valid&&!d.scrub_req_valid,
             "unrequested span created work in the shared modeled physical guard");
        if(!d.media_open) {
            need(!d.posted_take&&!d.owner_busy&&!d.audit_valid&&!d.posted_mem_req_valid&&!d.posted_mem_rsp_valid&&
                 !d.wb_req_ready&&!d.direct_req_ready&&!d.peer_req_ready&&!d.peer_rsp_valid&&
                 !d.fg_req_valid&&!d.fg_rsp_valid&&!d.native_req_valid&&!d.native_rsp_valid,
                 "cold registered mount accepted a posted owner, peer, or fabricated actual data debt");
            for(unsigned l=0;l<lanes;++l)need(!d.lane_req_valid[l],"cold registered mount drove actual lane guard input");
        }
        if(a_owed()||c_owed()||patch_owed()) {
            const auto x=a_owed()?WriteA:c_owed()?WriteC:WriteMerged;
            const auto& q=op[x];
            need(owner==q.owner&&!d.posted_take&&!d.posted_mem_rsp_valid&&!d.audit_valid&&
                 !bit(d.phy_cpl_valid,stripe(addr[q.img]))&&!phys_paid[x]&&backing[q.img]==initial[q.img],
                 "unpaid actual physical WRITE created an audit, new owner or media change");
            if(x==WriteA)++a_physical_hold;
            if(x==WriteC)++c_physical_hold;
            if(x==WriteMerged)++patch_physical_hold;
        }
    }

    void sources(Edge& e) {
        const unsigned n=fifo.size();
        need(n<=2&&d.wb_occ_count==n&&bool(d.wb_full)==(n==2)&&bool(d.wb_empty)==(n==0)&&
             d.wb_count_out==wb_out&&bool(d.wb_req_valid)==!fifo.empty()&&
             bool(d.wb_enq_ready)==(mode!=Typed&&(n<2||(d.wb_req_valid&&d.wb_req_ready))),
             "original frozen FIFO accounting or real full simultaneous drain readiness changed");
        need(bool(d.wb_enq_valid)==enq.has_value()&&bool(d.direct_req_valid)==direct.has_value(),
             "typed/frozen producer withdrew genuinely held VALID");
        if(enq) {
            const auto j=*enq;const auto& q=packet[j];
            need(mode!=Typed&&!st[j].queued&&d.wb_enq_id==q.id&&d.wb_enq_addr==q.addr&&
                 !d.wb_enq_poison&&d.wb_enq_partition==write_part&&unpack<64>(d.wb_enq_data)==data[j],
                 "original WB enqueue payload changed under real full/owner backpressure");
            if(d.wb_enq_ready)e.fifo_push=j;
            else if(n==2) {
                if(mode==Wrong)++cold_full_hold;
                if(mode==Posted&&j==D&&(owner==A||held))++full_pending;
            }
        }
        if(!fifo.empty()) {
            const auto j=fifo.front();const auto& q=packet[j];
            need(st[j].queued&&!st[j].booked&&d.wb_req_id==q.id&&d.wb_req_addr==q.addr&&
                 d.wb_req_write&&!d.wb_req_poison&&d.wb_req_partition==write_part&&
                 d.wb_req_strobe==full&&unpack<64>(d.wb_req_data)==data[j],
                 "original WB head no longer matched its exact queued typed bytes/address");
            if(d.wb_req_ready)e.fifo_pop=j;
        }
        if(d.wb_snoop_valid) {
            const auto it=std::find_if(fifo.rbegin(),fifo.rend(),[&](Job j){return packet[j].addr/64==d.wb_snoop_addr/64;});
            const bool hit=it!=fifo.rend();
            need(bool(d.wb_snoop_hit)==hit&&!d.wb_snoop_poison&&
                 unpack<64>(d.wb_snoop_data)==(hit?data[*it]:Beat{}),
                 "actual queued old D no longer exposed exact retained data at original WB snoop port");
        }
        if(direct) {
            const auto j=*direct;const auto& q=packet[j];
            need(mode==Typed&&!st[j].booked&&d.direct_req_write&&!d.direct_req_poison&&
                 d.direct_req_id==q.id&&d.direct_req_addr==q.addr&&d.direct_req_strobe==q.strobe&&
                 d.direct_req_partition==write_part&&unpack<64>(d.direct_req_data)==data[j],
                 "separate immutable direct WRITE tuple/strobes changed before its real owner capture");
            if(d.direct_req_ready)e.capture=j;
            else if(j==ParkedOffer&&d.parked)++post_park_hold;
        }
        if(mode!=Typed)e.capture=e.fifo_pop;
        else need(!d.wb_req_ready&&!e.fifo_pop,"direct alternate case drove old WB drain");
        need(bool(d.posted_take)==e.capture.has_value()&&bool(d.owner_busy)==owner.has_value(),
             "actual posted ownership did not equal the selected true frozen/alternate intake");
        if(e.capture) {
            const auto j=*e.capture;
            need(d.media_open&&mode!=Wrong&&!d.parked&&!owner&&j!=D&&j!=ParkedOffer,
                 "young raw offer captured early, while previous audit owned, or after parked");
            if(j==B)need(st[A].audited&&e.fifo_push==D&&n==2,"full FIFO B could pop only after true old audit plus simultaneous real D enqueue");
            if(j==C)need(st[B].audited,"C crossed original still-held B audit");
            if(j==Zero)need(st[Patch].audited,"zero direct capture replaced prior masked write audit");
            if(j==Bad)need(st[Zero].audited,"typed local bad replaced previous real logical no-op");
        }
        if(e.fifo_pop&&e.fifo_push&&n==2)++full_turnover;
        if(mode==Posted&&d.parked&&!owner&&n==1&&fifo.front()==D&&!d.wb_req_ready)++post_park_hold;
    }

    void typed_and_audit(Edge& e) {
        if(d.posted_mem_req_valid) {
            need(owner.has_value(),"typed P97 request had no actual accepted posted owner");
            const auto j=*owner;const auto& q=packet[j];
            need(st[j].booked&&!st[j].typed_req&&q.status!=LOCAL_REJECT&&d.posted_mem_req_write&&
                 !d.posted_mem_req_poison&&d.posted_mem_req_partition==write_part&&d.posted_mem_req_id==q.id&&
                 d.posted_mem_req_addr==q.addr&&d.posted_mem_req_strobe==q.strobe&&
                 unpack<64>(d.posted_mem_req_data)==data[j],
                 "owner lost exact real typed full address, tag/strobes/partition/data, or illegally forwarded local refusal");
            if(d.posted_mem_req_ready)e.mem_req=j;
        }
        if(d.posted_mem_rsp_valid) {
            need(owner.has_value(),"actual slot0 result had no real outstanding posted write");
            const auto j=*owner;const auto& q=packet[j];const auto last=terminal(j);
            const bool failed=q.status==BACKING_ERROR;
            need(st[j].typed_req&&st[j].fg_rsp&&!st[j].typed_rsp&&q.status!=LOCAL_REJECT&&
                 (j==Zero||(last!=Events&&phys_paid[last]&&native_paid[last]))&&
                 d.posted_mem_rsp_id==q.id&&d.posted_mem_rsp_addr==q.addr&&
                 bool(d.posted_mem_rsp_error)==failed&&bool(d.posted_mem_rsp_poison)==failed&&
                 unpack<64>(d.posted_mem_rsp_data)==Beat{}&&d.posted_mem_rsp_ready,
                 "actual typed P97 result did not pay exact same owned address and preserve genuine lower error/poison");
            e.mem_rsp=j;
        }
        if(held)need(d.audit_valid,"backpressured immutable exact audit withdrew");
        if(!d.audit_valid)return;
        need(owner.has_value(),"unsolicited receipt turned a posted acceptance into media completion");
        const auto j=*owner;const auto& q=packet[j];const auto& s=st[j];
        const Audit got{d.audit_txn_id,d.audit_addr,d.audit_partition,d.audit_strobe,d.audit_status};
        need(s.booked&&!s.audited&&got==Audit{q.id,q.addr,write_part,q.strobe,q.status}&&
             (!held||*held==got)&&bool(d.parked)==(q.status==BACKING_ERROR||q.status==LOCAL_REJECT),
             "held audit lost true identity/scope/strobes/typed result or error quarantine");
        if(q.status==LOCAL_REJECT)need(!s.typed_req&&!s.escrow&&!s.guard&&!s.fg_rsp&&!s.typed_rsp,
                                       "local alias rejection was allowed to book alternate lower/native work");
        else need(s.typed_rsp,"audit appeared before matching actual accepted P97 record response");
        if(j==Zero)need(backing[ImgB]==merged_code,"true logical no-op changed old merged bytes");
        if(j==A&&!d.audit_ready)++a_audit_hold;
        if(j==C&&!d.audit_ready)++c_audit_hold;
        e.audit=got;
        if(d.audit_ready)e.audit_take=j;
    }
    void peer(Edge& e) {
        need(bool(d.peer_req_valid)==peer_offer,"independent old-held typed peer VALID withdrew");
        if(peer_offer) {
            need(d.peer_req_id==shared_id&&d.peer_req_addr==peer_addr&&d.peer_req_partition==peer_part&&
                 !d.peer_req_write&&!d.peer_req_poison&&!d.peer_req_strobe&&unpack<64>(d.peer_req_data)==Beat{},
                 "immutable low same-ID peer tuple changed while held");
            if(d.peer_req_ready) {
                need(mode==Posted&&a_owed()&&!peer_taken,"peer did not accept independently of prior real A WRITE");
                e.peer_take=true;
            } else ++peer_offer_wait;
        }
        if(held_peer)need(d.peer_rsp_valid,"stalled real typed peer result withdrew");
        if(!d.peer_rsp_valid)return;
        const PeerHead got{d.peer_rsp_id,d.peer_rsp_addr,unpack<64>(d.peer_rsp_data),
                            bool(d.peer_rsp_error),bool(d.peer_rsp_poison)};
        need(a_owed()&&peer_taken==1&&peer_fg_paid&&!peer_retired&&native_paid[ReadPeer]&&
             got==PeerHead{shared_id,peer_addr,init_value[ImgPeer],false,false}&&(!held_peer||*held_peer==got),
             "same numeric low peer result was not a separate actual correct data obligation while A still owed");
        e.peer=got;e.peer_pay=d.peer_rsp_ready;
        if(e.peer_pay)++peer_early;else ++peer_hold;
    }
    void fabric(Edge& e) {
        if(bit(d.fg_req_valid,0)) {
            need(owner.has_value(),"actual slot0 guard offer lacked captured posted owner");
            const auto j=*owner;const auto& q=packet[j];
            need(st[j].typed_req&&!st[j].escrow&&q.status!=LOCAL_REJECT&&bit(d.fg_req_write,0)&&
                 d.fg_req_tag[0]==q.id&&d.fg_req_beat[0]==q.addr/64&&d.fg_req_strobe[0]==q.strobe&&
                 unpack<64>(d.fg_req_data[0])==data[j],
                 "foreground posted guard lost write provenance, true full beat, strobe or payload");
            if(bit(d.fg_req_ready,0))e.fg_req=j;
        }
        if(bit(d.fg_req_valid,1)) {
            need(peer_taken==1&&!peer_escrow&&!bit(d.fg_req_write,1)&&d.fg_req_tag[1]==shared_id&&
                 d.fg_req_beat[1]==peer_addr/64&&!d.fg_req_strobe[1]&&unpack<64>(d.fg_req_data[1])==Beat{},
                 "real separate peer guard offer lost exact prior typed owner/equal ID");
            e.peer_escrow=bit(d.fg_req_ready,1);
        }
        if(bit(d.fg_rsp_valid,0)) {
            need(owner.has_value(),"actual slot0 lower result lacked posted write owner");
            const auto j=*owner;const auto& q=packet[j];
            const auto x=terminal(j);
            need(st[j].guard&&!st[j].fg_rsp&&(j==Zero||(x!=Events&&native_paid[x]&&phys_paid[x]))&&
                 bit(d.fg_rsp_write,0)&&d.fg_rsp_tag[0]==q.id&&
                 bit(d.fg_rsp_error,0)==(q.status==BACKING_ERROR)&&!bit(d.fg_rsp_corrected,0)&&
                 unpack<64>(d.fg_rsp_data[0])==Beat{},"posted guard return did not follow true stock native pay/logical no-op");
            if(bit(d.fg_rsp_ready,0))e.fg_rsp=j;
        }
        if(bit(d.fg_rsp_valid,1)) {
            need(peer_guarded&&native_paid[ReadPeer]&&phys_paid[ReadPeer]&&!peer_fg_paid&&
                 !bit(d.fg_rsp_write,1)&&d.fg_rsp_tag[1]==shared_id&&!bit(d.fg_rsp_error,1)&&
                 !bit(d.fg_rsp_corrected,1)&&unpack<64>(d.fg_rsp_data[1])==init_value[ImgPeer],
                 "peer foreground result lost exact separate paid lower client, type or data");
            e.peer_fg=bit(d.fg_rsp_ready,1);
        }
        for(unsigned l=0;l<lanes;++l) {
            const unsigned v=d.lane_req_valid[l],take=v&d.lane_req_ready[l];
            need(!(v&~3u)&&!(take&(take-1)),"foreign or multiple physical guarded lane requests");
            if(bit(v,0)) {
                need(owner.has_value(),"actual slot0 stripe guard lacks accepted owner");
                const auto j=*owner;const auto& q=packet[j];const auto& s=st[j];
                need(s.escrow&&s.escrow_at<cycle&&!s.guard&&stripe(q.addr)==l&&
                     d.lane_req_local[l][0]==local(q.addr)&&d.lane_req_op[l][0]==WRITE&&d.lane_req_tag[l][0]==q.id,
                     "actual posted lane lost exact prior escrow/local beat/type/original source tag");
                if(bit(take,0)){need(!e.lane_take,"one posted guard was offered to two true stripes");e.lane_take=j;}
            }
            if(bit(v,1)) {
                need(peer_escrow&&peer_escrow_at<cycle&&!peer_guarded&&l==stripe(peer_addr)&&
                     d.lane_req_local[l][1]==local(peer_addr)&&d.lane_req_op[l][1]==READ&&d.lane_req_tag[l][1]==shared_id,
                     "actual peer guard route crossed slice namespace or backing address");
                if(bit(take,1))e.peer_guard=true;
            }
        }
    }
    void native(Edge& e) {
        for(unsigned l=0;l<lanes;++l) {
            if(bit(d.native_req_valid,l)) {
                const auto x=next_native(l);
                need(x!=Events&&!flight[l],"unowned native request or more than one physical flight");
                const auto& q=op[x];
                const bool owner_ok=x==ReadPeer?peer_guarded&&a_owed():owner==q.owner&&st[q.owner].guard;
                need(owner_ok&&!native_booked[x]&&stripe(addr[q.img])==l&&d.native_req_beat[l]==local(addr[q.img])&&
                     bit(d.native_req_write,l)==q.write&&unpack<64>(d.native_req_data[l])==native_data(x)&&
                     (x!=WriteMerged||(native_paid[ReadOld]&&phys_paid[ReadOld])),
                     "actual native request skipped its original guard, proper RMW old READ or exact full expanded data");
                if(bit(d.native_req_ready,l))e.native[l]=Flight{x,unsigned(d.native_req_tag[l]),std::nullopt,0,false,{}};
            }
            if(bit(d.native_rsp_valid,l)) {
                need(flight[l]&&flight[l]->paid,"actual native returned without real matched physical pay");
                const auto& f=*flight[l];const auto& q=op[f.event];
                need(!native_paid[f.event]&&d.native_rsp_tag[l]==f.native_tag&&bit(d.native_rsp_write,l)==q.write&&
                     bit(d.native_rsp_error,l)==q.failed&&!bit(d.native_rsp_corrected,l)&&
                     unpack<64>(d.native_rsp_data[l])==(q.write?Beat{}:init_value[q.img]),
                     "physical terminal native result lost true original direction/ID, old bytes or real write error");
                if(bit(d.native_rsp_ready,l))e.native_pay[l]=f.event;
            }
        }
    }
    void phy(Edge& e) {
        for(unsigned l=0;l<lanes;++l) {
            if(bit(d.phy_cmd_valid&d.phy_cmd_ready,l)) {
                const unsigned o=d.phy_cmd_op[l],b=d.phy_cmd_bank[l],r=d.phy_cmd_row[l],c=d.phy_cmd_col[l];
                const unsigned token=d.phy_cmd_token[l];const auto code=unpack<72>(d.phy_cmd_wcode[l]);
                need(b<8&&o<=Ref,"unknown actual physical bank or operation");
                const auto open=rows[l][b];
                if(o==Rd||o==Wr) {
                    need(d.media_open&&flight[l]&&!flight[l]->token&&open&&*open==r,
                         "actual physical CAS did not follow accepted native request/open model row");
                    const auto x=flight[l]->event;const auto& q=op[x];
                    need(!cas_seen[x]&&((o==Wr)==q.write)&&((Wide(r)*8+b)*64+c)*256+64*l==addr[q.img]&&
                         backing[q.img]==initial[q.img]&&code==(q.write?write_code(x):Code{}),
                         "actual CAS escaped physical stripe/full 576-bit code or modified modeled media early");
                    e.cas[l]=Cas{token,q.write?code:backing[q.img]};
                } else {
                    need(!token&&code==Code{},"maintenance carried data token or codeword");
                    if(o==Act){need(!open,"ACT in modeled already opened bank");e.act_bank[l]=b;e.act_row[l]=r;}
                    else if(o==Pre){need(open.has_value(),"PRE before modeled ACT");e.pre_bank[l]=b;}
                    else {need(!open,"REF into open bank");e.ref[l]=true;}
                }
            }
            if(bit(d.phy_cpl_valid,l)) {
                need(flight[l]&&flight[l]->token&&bit(d.phy_cpl_ready,l),"actual physical terminal had no properly owed token");
                const auto& f=*flight[l];const auto x=f.event;const auto& q=op[x];
                need(!f.paid&&!phys_paid[x]&&cas_seen[x]&&f.due<=cycle&&d.phy_cpl_token[l]==*f.token&&
                     bit(d.phy_cpl_write,l)==q.write&&bit(d.phy_cpl_error,l)==q.failed&&
                     unpack<72>(d.phy_cpl_rcode[l])==(q.write?Code{}:f.snapshot),
                     "actual paid matching PHY terminal did not echo exact old token/direction/error/contents");
                e.phy_pay[l]=x;
            }
        }
    }

    void commit(const Edge& e) {
        if(e.format){++formats;d.media_format_valid=0;}
        // The original full FIFO can pop B and append D on exactly one
        // edge; the newly appended record is not the owner's capture.
        if(e.fifo_pop){fifo.pop_front();++wb_out;}
        if(e.fifo_push){fifo.push_back(*e.fifo_push);st[*e.fifo_push].queued=true;++wb_in;enq.reset();d.wb_enq_valid=0;}
        if(e.capture) {
            owner=e.capture;st[*owner].booked=true;++owner_takes;
            if(mode==Typed){direct.reset();d.direct_req_valid=0;}
        }
        if(e.mem_req){st[*e.mem_req].typed_req=true;++lower_takes;}
        if(e.fg_req){st[*e.fg_req].escrow=true;st[*e.fg_req].escrow_at=cycle;++fg_takes;}
        if(e.lane_take){st[*e.lane_take].guard=true;++guard_takes;}
        if(e.fg_rsp){st[*e.fg_rsp].fg_rsp=true;++fg_returns;}
        if(e.mem_rsp){st[*e.mem_rsp].typed_rsp=true;++lower_returns;}
        if(e.audit&&!e.audit_take)held=e.audit;
        if(e.audit_take) {
            const auto j=*e.audit_take;
            st[j].audited=true;++audits;
            switch(packet[j].status) {
                case CLEAN_ACK:++ack_good;break;
                case BACKING_ERROR:++ack_error;break;
                case LOGICAL_NOOP:++ack_noop;break;
                default:++ack_local;break;
            }
            owner.reset();held.reset();
        }
        if(e.peer_take){++peer_taken;peer_offer=false;d.peer_req_valid=0;}
        if(e.peer_escrow){peer_escrow=true;peer_escrow_at=cycle;++fg_takes;}
        if(e.peer_guard){peer_guarded=true;++guard_takes;}
        if(e.peer_fg){peer_fg_paid=true;++fg_returns;}
        if(e.peer&&!e.peer_pay)held_peer=e.peer;
        if(e.peer_pay){++peer_retired;held_peer.reset();}
        for(unsigned l=0;l<lanes;++l) {
            if(e.act_bank[l])rows[l][*e.act_bank[l]]=e.act_row[l];
            if(e.pre_bank[l])rows[l][*e.pre_bank[l]].reset();
            if(e.ref[l]&&mode==Wrong&&formats&&!e.format)++refs[l];
            if(e.native[l]) {
                flight[l]=e.native[l];native_booked[flight[l]->event]=true;++cursor[l];
            }
            if(e.cas[l]) {
                auto& f=*flight[l];const auto& c=*e.cas[l];
                f.token=c.token;f.due=cycle+4;f.snapshot=c.code;cas_seen[f.event]=true;
                if(op[f.event].write)++phy_writes;else ++phy_reads;
            }
            if(e.phy_pay[l]) {
                auto& f=*flight[l];const auto x=*e.phy_pay[l];const auto& q=op[x];
                // Only this modeled successful matching WRITE updates the
                // fixture store. A reported failure is not physical rollback.
                if(q.write&&!q.failed)backing[q.img]=f.snapshot;
                if(q.failed)++phy_errors;
                f.paid=true;phys_paid[x]=true;++phy_pays;
            }
            if(e.native_pay[l]){native_paid[*e.native_pay[l]]=true;flight[l].reset();++native_pays;}
        }
    }
    void tick() {
        need(cycle<5200,"bounded real posted/P97 model did not settle");
        d.clk=0;drive_phy();d.eval();
        Edge e;
        if(!d.reset){header(e);sources(e);typed_and_audit(e);peer(e);fabric(e);native(e);phy(e);}
        d.clk=1;d.eval();
        if(!d.reset)commit(e);
        ++cycle;
        d.clk=0;drive_phy();d.eval();
    }
    void reset() {
        d.clk=0;d.reset=1;d.use_direct=mode==Typed;
        d.media_format_valid=d.media_format=0;
        d.wb_enq_valid=d.wb_enq_poison=d.wb_snoop_valid=0;d.wb_enq_id=d.wb_enq_addr=d.wb_enq_partition=d.wb_snoop_addr=0;
        pack(d.wb_enq_data,Beat{});
        d.direct_req_valid=d.direct_req_write=d.direct_req_poison=0;d.direct_req_addr=d.direct_req_id=0;
        d.direct_req_strobe=d.direct_req_partition=0;pack(d.direct_req_data,Beat{});
        d.peer_req_valid=d.peer_req_write=d.peer_req_poison=d.peer_rsp_ready=0;
        d.peer_req_id=d.peer_req_addr=d.peer_req_strobe=d.peer_req_partition=0;pack(d.peer_req_data,Beat{});
        d.foreground_busy_hint=d.span_run_valid=d.span_rsp_ready=d.audit_ready=0;
        d.span_run_tag=d.span_run_start_addr=d.span_run_end_addr=0;
        d.span_run_max_attempts=d.span_run_max_lane_cycles=d.span_run_gap_cycles=0;
        seed();step(6);d.reset=0;tick();
    }
    void mount_good() {
        d.media_format=rs_format;d.media_format_valid=1;
        until([&]{return d.media_open;},"legal declaration did not register");
    }
    void wb_offer(Job j) {
        need(j<=D&&!enq&&!st[j].queued&&mode!=Typed,"test attempted to replace immutable old WB enqueue");
        enq=j;d.wb_enq_valid=1;d.wb_enq_addr=packet[j].addr;d.wb_enq_id=packet[j].id;
        d.wb_enq_partition=write_part;d.wb_enq_poison=0;pack(d.wb_enq_data,data[j]);
    }
    void enqueue(Job j) {
        wb_offer(j);
        until([&]{return st[j].queued;},"original WB enq did not genuinely accept full standard sector");
    }
    void direct_offer(Job j) {
        need(j>=Patch&&mode==Typed&&!direct&&!st[j].booked,"test replaced immutable separate typed input");
        direct=j;d.direct_req_valid=1;d.direct_req_write=1;d.direct_req_poison=0;
        d.direct_req_addr=packet[j].addr;d.direct_req_id=packet[j].id;d.direct_req_strobe=packet[j].strobe;
        d.direct_req_partition=write_part;pack(d.direct_req_data,data[j]);
    }
    void start_peer() {
        need(!peer_offer&&!peer_taken,"test replaced existing low peer offer");
        peer_offer=true;d.peer_req_valid=1;d.peer_req_write=0;d.peer_req_poison=0;
        d.peer_req_id=shared_id;d.peer_req_addr=peer_addr;d.peer_req_strobe=0;d.peer_req_partition=peer_part;
        pack(d.peer_req_data,Beat{});
    }
    void take_audit(Job j,unsigned hold=0) {
        until([&]{return owner==j&&held.has_value();},"exact true owned audit never became valid");
        step(hold);d.audit_ready=1;tick();d.audit_ready=0;
        need(st[j].audited&&!owner&&!held,"ready did not retire the prior held matching actual audit");
    }
    void verify_event(Event x) {
        need(native_booked[x]&&cas_seen[x]&&phys_paid[x]&&native_paid[x],
             "missing actual matched physical/provenance edge in completed modeled event");
    }
    void verify_terminal(Job j,bool lower) {
        const auto& q=st[j];
        need(q.booked&&q.audited&&q.typed_req==lower&&q.escrow==lower&&
             q.guard==lower&&q.fg_rsp==lower&&q.typed_rsp==lower,
             "owner, audit and P97 provenance did not agree for this true transaction");
    }
    void mounted() {
        phase="registered RS1 format and genuine old A removal from frozen FIFO";
        mount_good();enqueue(A);
        until([&]{return a_owed();},"old genuine A last legal physical WRITE never became owed");
        need(wb_out==1&&owner_takes==1&&lower_takes==1&&owner==A&&fifo.empty()&&
             !lower_returns&&!audits&&st[A].guard&&backing[ImgA]==initial[ImgA],
             "an old FIFO posted removal was not the same event as durable physical acknowledgment");

        phase="A WRITE still owed: exact B/C fill original depth two, D immutable, separate same-ID peer";
        enqueue(B);enqueue(C);wb_offer(D);start_peer();
        until([&]{return held_peer.has_value();},"genuine disjoint low slot1 result did not precede actual old A");
        step(8);
        need(a_owed()&&fifo==std::deque<Job>{B,C}&&enq==D&&owner==A&&!st[D].queued&&peer_hold>=8&&
             wb_in==3&&wb_out==1&&full_pending>=8&&!audits&&!phys_paid[WriteA],
             "old B/C FIFO did not remain truly full while old acknowledged peer and real A are independent");
        d.peer_rsp_ready=1;tick();d.peer_rsp_ready=0;
        need(peer_early==1&&peer_retired==1&&a_owed()&&!held_peer,"real independent typed peer failed to pay before old A");

        phase="A matched physical and typed P97 terminal; separately hold exact audit and full raw WB";
        release_a=true;
        until([&]{return owner==A&&held.has_value();},"original clean A Audit did not reflect actual P97");
        step(8);
        need(st[A].typed_rsp&&phys_paid[WriteA]&&native_paid[WriteA]&&backing[ImgA]==encoded[A]&&
             a_audit_hold>=8&&fifo==std::deque<Job>{B,C}&&enq==D&&!st[B].booked&&!audits,
             "already paid A physical backing prematurely released old held audit ownership");
        take_audit(A);
        need(!st[B].booked&&!st[D].queued&&fifo==std::deque<Job>{B,C},
             "B/D entered on the same edge that paid the prior audit");
        until([&]{return st[B].booked&&st[D].queued;},"old WB did not actually pop B and append D from full");
        need(full_turnover==1&&fifo==std::deque<Job>{C,D}&&owner==B&&!st[D].booked&&wb_out==2,
             "real full simultaneous B checkout/D enqueue changed old queue/order/debt");
        take_audit(B,5);

        phase="held C matched error WRITE, real typed failed audit, no later D checkout";
        until([&]{return c_owed();},"exact C real physical WRITE did not book owed error token");
        step(8);
        need(owner==C&&fifo==std::deque<Job>{D}&&c_physical_hold>=8&&!st[D].booked&&
             !phys_paid[WriteC]&&backing[ImgC]==initial[ImgC],"failed C anticipation altered D ownership or media");
        release_c=true;
        until([&]{return owner==C&&held.has_value();},"matched C WRITE error did not become genuine BACKING_ERROR");
        step(8);
        need(c_audit_hold>=8&&d.parked&&d.owner_busy&&st[C].typed_rsp&&held->status==BACKING_ERROR&&
             owner==C&&fifo==std::deque<Job>{D}&&!st[D].booked,"real failed audit stopped retaining its original owner/D");
        take_audit(C);
        d.wb_snoop_valid=1;d.wb_snoop_addr=D_addr;
        step(10);
        auto wanted=initial;wanted[ImgA]=encoded[A];wanted[ImgB]=encoded[B];
        need(d.parked&&!d.owner_busy&&fifo==std::deque<Job>{D}&&d.wb_snoop_hit&&
             unpack<64>(d.wb_snoop_data)==data[D]&&!st[D].booked&&post_park_hold>=10&&
             wb_in==4&&wb_out==3&&owner_takes==3&&lower_takes==3&&lower_returns==3&&audits==3&&
             ack_good==2&&ack_error==1&&!ack_noop&&!ack_local&&
             peer_taken==1&&peer_retired==1&&fg_takes==4&&fg_returns==4&&guard_takes==4&&
             phy_reads==1&&phy_writes==3&&phy_pays==4&&native_pays==4&&phy_errors==1&&backing==wanted,
             "final independent WB removal/real typed audit counts or owed D/model-only payload reconciliation changed");
        for(const auto j:{A,B,C})verify_terminal(j,true);
        for(const auto x:{WriteA,WriteB,WriteC,ReadPeer})verify_event(x);
        std::cout<<"PASS l2_p2_guarded_posted_write_owner_mounted checks="<<checks<<" cycles="<<cycle
                 <<" wb_enqueues="<<wb_in<<" wb_dequeues="<<wb_out<<" wb_retained="<<fifo.size()
                 <<" owner_takes="<<owner_takes<<" p97_takes="<<lower_takes<<" p97_receipts="<<lower_returns
                 <<" audits="<<audits<<" clean_acks="<<ack_good<<" backing_errors="<<ack_error
                 <<" fifo_full_hold="<<full_pending<<" full_turnovers="<<full_turnover<<" parked_d_hold="<<post_park_hold
                 <<" a_phy_hold="<<a_physical_hold<<" a_audit_hold="<<a_audit_hold
                 <<" c_phy_hold="<<c_physical_hold<<" c_audit_hold="<<c_audit_hold
                 <<" peer_takes="<<peer_taken<<" peer_results="<<peer_retired<<" peer_paid_old_owed="<<peer_early
                 <<" lane_admits="<<guard_takes<<" phy_reads="<<phy_reads<<" phy_writes="<<phy_writes
                 <<" phy_errors="<<phy_errors<<" native_returns="<<native_pays<<" modeled_positive_writes="<<ack_good<<'\n';
    }
    void typed_masks() {
        phase="separate posted typed producer; actual partial RMW old and merged matched WRITE";
        mount_good();direct_offer(Patch);
        until([&]{return patch_owed();},"actual split read-old/full merged WRITE never booked");
        step(8);
        need(owner==Patch&&st[Patch].guard&&native_paid[ReadOld]&&phys_paid[ReadOld]&&
             !phys_paid[WriteMerged]&&patch_physical_hold>=8&&backing[ImgB]==initial[ImgB],
             "true typed masked WRITE did not preserve original stored bytes until matching physical terminal");
        release_patch=true;take_audit(Patch,5);

        phase="same-address nonpoison typed zero mask, real guard ack not native or media";
        direct_offer(Zero);take_audit(Zero,5);
        need(st[Zero].guard&&st[Zero].typed_rsp&&ack_noop==1&&
             phy_reads==1&&phy_writes==1&&native_pays==2&&backing[ImgB]==merged_code,
             "actual zero mask did bypass its genuine guard or wrote backing");

        phase="full-width alias locally declined, exact quarantined audit and held next typed WRITE";
        direct_offer(Bad);
        until([&]{return owner==Bad&&held.has_value();},"full-width high alias did not yield distinct LOCAL_REJECT");
        direct_offer(ParkedOffer);take_audit(Bad,6);
        step(10);
        auto wanted=initial;wanted[ImgB]=merged_code;
        need(d.parked&&!d.owner_busy&&direct==ParkedOffer&&d.direct_req_valid&&!st[ParkedOffer].booked&&
             post_park_hold>=10&&audits==3&&owner_takes==3&&ack_good==1&&ack_noop==1&&ack_local==1&&!ack_error&&
             !wb_in&&!wb_out&&fifo.empty()&&!peer_taken&&lower_takes==2&&lower_returns==2&&
             fg_takes==2&&fg_returns==2&&guard_takes==2&&
             phy_reads==1&&phy_writes==1&&phy_pays==2&&native_pays==2&&!phy_errors&&backing==wanted,
             "typed separate alternate escaped local/zero/merged memory scope or new credit after park");
        verify_terminal(Patch,true);verify_terminal(Zero,true);verify_terminal(Bad,false);
        verify_event(ReadOld);verify_event(WriteMerged);
        std::cout<<"PASS l2_p2_guarded_posted_write_owner_typed_masks checks="<<checks<<" cycles="<<cycle
                 <<" wb_enqueues="<<wb_in<<" wb_dequeues="<<wb_out<<" owner_takes="<<owner_takes
                 <<" p97_takes="<<lower_takes<<" p97_receipts="<<lower_returns<<" audits="<<audits
                 <<" clean_acks="<<ack_good<<" logical_noops="<<ack_noop<<" local_rejects="<<ack_local
                 <<" partial_phy_hold="<<patch_physical_hold<<" parked_offer_hold="<<post_park_hold
                 <<" lane_admits="<<guard_takes<<" phy_reads="<<phy_reads<<" phy_writes="<<phy_writes
                 <<" phy_errors="<<phy_errors<<" native_returns="<<native_pays<<'\n';
    }
    void wrong_first() {
        phase="real old WB captures two cold records, no new posted owner; immutable peer and third old enq";
        enqueue(A);enqueue(B);wb_offer(C);start_peer();
        d.audit_ready=1;d.peer_rsp_ready=1;step(7);
        d.media_format=0;d.media_format_valid=1;
        until([&]{return d.media_format_fault;},"wrong first actual latch did not reject medium");
        d.media_format=rs_format;d.media_format_valid=1;
        until([&]{return refs[0]&&refs[1]&&refs[2]&&refs[3];},"closed operator did not allow four actual REF lanes");
        step(8);
        need(d.media_format_valid&&d.media_format==rs_format&&!d.media_format_ready&&d.media_format_fault&&
             !d.media_open&&formats==1&&fifo==std::deque<Job>{A,B}&&enq==C&&peer_offer&&
             d.wb_enq_valid&&d.wb_req_valid&&!d.wb_req_ready&&d.peer_req_valid&&
             cold_full_hold>=16&&peer_offer_wait==cold_full_hold&&wb_in==2&&!wb_out&&!owner_takes&&!owner&&
             !peer_taken&&!peer_retired&&!lower_takes&&!lower_returns&&!audits&&!fg_takes&&!guard_takes&&
             !phy_reads&&!phy_writes&&!native_pays&&backing==initial,
             "wrong first format reopened or disguised old FIFO acceptance as new posted/peer/PHY debt");
        std::cout<<"PASS l2_p2_guarded_posted_write_owner_wrong_first checks="<<checks<<" cycles="<<cycle
                 <<" format_accepts="<<formats<<" wb_enqueues="<<wb_in<<" wb_dequeues="<<wb_out
                 <<" wb_retained="<<fifo.size()<<" held_full="<<cold_full_hold<<" held_peer="<<peer_offer_wait
                 <<" owner_takes="<<owner_takes<<" p97_takes="<<lower_takes<<" audits="<<audits
                 <<" phy_reads="<<phy_reads<<" phy_writes="<<phy_writes
                 <<" ref0="<<refs[0]<<" ref1="<<refs[1]<<" ref2="<<refs[2]<<" ref3="<<refs[3]<<'\n';
        // End with denied old tail/peer/correct-declaration offers unchanged.
    }
public:
    explicit Bench(Mode m):mode(m){}
    void run(){reset();if(mode==Posted)mounted();else if(mode==Typed)typed_masks();else wrong_first();d.final();}
};
} // namespace

int main(int argc,char** argv) {
    Mode mode=Posted;
    if(argc==2) {
        const std::string arg(argv[1]);
        if(arg=="--typed-masks")mode=Typed;
        else if(arg=="--wrong-first")mode=Wrong;
        else {std::cerr<<"unknown P99 mode\n";return 2;}
    } else if(argc!=1)return 2;
    Verilated::commandArgs(argc,argv);
    try{Bench b(mode);b.run();return 0;}
    catch(const std::exception& e){std::cerr<<"FAIL l2_p2_guarded_posted_write_owner "<<e.what()<<'\n';return 1;}
}

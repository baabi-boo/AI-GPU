// SPDX-License-Identifier: Apache-2.0
// Scoped read/write composition: actual stock L2 and posted owner on two
// dedicated typed P97 slots. Only real physical CAS receives modeled return.
#include "Vtb_l2_p2_clean_read_posted_write_top.h"
#include "verilated.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte=std::uint8_t;
using Wide=std::uint64_t;
using Beat=std::array<Byte,64>;
using Code=std::array<Byte,72>;

constexpr unsigned lanes=4, rs_format=1, writer=0, reader=1, write_part=1, read_part=6;
constexpr unsigned equal_id=0xa6, warm_id=0xa7, other_id=0xb8, fresh_id=0xb9;
constexpr unsigned src=0,dst=3, DATA_S=1,DATA_E=2,MOESI_S=1,MOESI_E=2,DIR_POISON=21;
constexpr unsigned READ=0,WRITE=1,CLEAN_ACK=0,BACKING_ERROR=2;
constexpr Wide waddr=0x1040,fresh_addr=0x1080,aaddr=0xffffff80ULL,baddr=0xffffff00ULL,full=~Wide(0);
constexpr bool bit(Wide x,unsigned i){return (x>>i)&1u;}
constexpr unsigned stripe(Wide a){return unsigned((a>>6)&3u);}
constexpr unsigned local(Wide a){return unsigned(a>>8);}
static_assert(stripe(waddr)==1&&stripe(aaddr)==2&&stripe(baddr)==0&&local(waddr)==0x10);
static_assert(local(aaddr)==0xffffff&&local(baddr)==0xffffff&&aaddr/128!=baddr/128);
static_assert(aaddr%128==0&&baddr%128==0&&fresh_addr%64==0);

enum Mode { Mounted, WriterError, Wrong };
enum Get : unsigned { First, Warm, Other, Gets };
enum Media : unsigned { Posted, UpperA, UpperB, Medias };
struct Demand {Wide addr;unsigned id;bool wr;};
constexpr std::array<Demand,Medias> request{{
    {waddr,equal_id,true},{aaddr,equal_id,false},{baddr,other_id,false},
}};
constexpr std::array<Media,lanes> lane_owner{UpperB,Posted,UpperA,Medias};
constexpr std::array<Wide,Gets> cache_addr{aaddr,aaddr,baddr};
constexpr std::array<unsigned,Gets> cache_id{equal_id,warm_id,other_id};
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

struct CacheHead {
    unsigned id=0,op=0,state=0,sector=0,source=0,dest=0;
    Wide addr=0;
    Beat data{};
    bool local_error=false,dirty=false,ce=false,ue=false,poison=false;
    bool operator==(const CacheHead&) const=default;
};
struct Audit {
    unsigned id=0;
    Wide addr=0;
    unsigned part=0;
    Wide strobe=0;
    unsigned status=0;
    bool operator==(const Audit&) const=default;
};
struct GetState {
    bool admitted=false,stock=false,lookup=false,lookup_result=false,bank=false,bank_ack=false;
    bool fill=false,slc_fill_rsp=false,retired=false;
};
struct Slot {
    bool typed_req=false,guard_escrow=false,guard=false,native=false,cas=false,physical=false,native_rsp=false;
    bool guard_rsp=false,typed_rsp=false;
    unsigned escrow_at=0,native_tag=0,physical_token=0,due=0;
    Code snapshot{};
};
struct Slc {
    Get job;
    bool fill;
};
struct Cas {unsigned token;Code snapshot;};

// Each real edge is sampled against prior ownership. Only updating this
// after clk high permits a later step to consume the observed fresh debt.
struct Edge {
    bool format=false,posted=false,audit_fire=false,stock_req=false,stock_rsp=false,cache_pay=false;
    bool slc_rsp=false,bank=false,bank_ack=false;
    std::optional<Get> cache_req;
    std::optional<CacheHead> cache_head;
    std::optional<Audit> audit;
    std::optional<Slc> slc;
    std::array<bool,Medias> typed_req{},escrow{},lane_guard{},physical{},native_rsp{},guard_rsp{},typed_rsp{};
    std::array<std::optional<unsigned>,Medias> native{};
    std::array<std::optional<Cas>,Medias> cas{};
    std::array<std::optional<unsigned>,lanes> act_bank{},act_row{},pre_bank{};
    std::array<bool,lanes> ref{};
};

class Bench {
    Vtb_l2_p2_clean_read_posted_write_top d;
    const Mode mode;
    const char* phase="reset";
    unsigned cycle=0,checks=0,formats=0;
    unsigned posted_takes=0,write_lower_takes=0,write_lower_results=0,write_audits=0;
    unsigned cache_takes=0,stock_takes=0,cache_results=0,stock_results=0,read_lower_takes=0,read_lower_results=0;
    unsigned guard_inputs=0,guard_results=0,lane_admits=0,phy_reads=0,phy_writes=0,phy_pays=0,phy_errors=0,native_results=0;
    unsigned fills=0,bank_writes=0,bank_write_acks=0,bank_reads=0,bank_read_acks=0,slc_hits=0,slc_misses=0;
    unsigned a_before_write=0,warm_before_write=0,good_audit_peer=0,bad_audit_peer=0,after_bad_peer=0;
    unsigned write_hold=0,audit_hold=0,first_data_hold=0,cold_write_hold=0,cold_read_hold=0,parked_block=0;
    bool release_write=false,write_owned=false,younger_offer=false,old_posted=false;
    std::optional<Get> read_offer,active;
    std::optional<Slc> slc;
    std::optional<CacheHead> held_read;
    std::optional<Audit> held_audit;
    std::array<GetState,Gets> get_state{};
    std::array<Slot,Medias> slot{};
    std::array<unsigned,lanes> refs{};
    std::array<std::array<std::optional<unsigned>,8>,lanes> row{};
    std::array<Beat,Medias> value{};
    std::array<Code,Medias> backing{},init{};
    Beat posted_data{},fresh_data{};
    Code posted_code{};

    void need(bool x,const char* text) {
        ++checks;
        if(!x)throw std::runtime_error("cycle="+std::to_string(cycle)+" phase="+phase+" "+text);
    }
    template<class F> void until(F f,const char* text) {
        for(unsigned i=0;i<1800&&!f();++i)tick();
        need(f(),text);
    }
    void step(unsigned n){while(n--)tick();}
    bool failed() const {return mode==WriterError;}
    bool write_owed() const {return slot[Posted].cas&&!slot[Posted].physical&&!release_write;}
    bool failed_audit_held() const {return failed()&&held_audit&&!write_audits;}
    bool reader_debt() const {
        return (slot[UpperA].typed_req&&!slot[UpperA].typed_rsp)||(slot[UpperB].typed_req&&!slot[UpperB].typed_rsp);
    }
    static Media record(Get t) {return t==First?UpperA:t==Other?UpperB:Medias;}
    static Media image(Get t) {return t==Other?UpperB:UpperA;}
    Beat native_value(Media m) const {return m==Posted?Beat{}:value[m];}
    void seed() {
        Beat a{};
        for(unsigned i=0;i<64;++i)a[i]=Byte(i);
        const auto known=encode(a);
        const std::array<Byte,8> parity{0xa9,0xdc,0x83,0xc2,0x20,0x87,0x5d,0x8b};
        need(std::equal(parity.begin(),parity.end(),known.begin()+64),"independent RS1 reference anchor changed");
        for(unsigned i=0;i<Medias;++i){
            value[i]=pattern(0x73+31*i);init[i]=encode(value[i]);
            for(unsigned j=0;j<i;++j)need(init[j]!=init[i],"independent physical media canaries alias");
        }
        posted_data=pattern(0xc1);fresh_data=pattern(0xe7);posted_code=encode(posted_data);backing=init;
        need(posted_code!=init[Posted]&&posted_data!=fresh_data,"weak successful store and denied-writer byte canaries");
    }
    void drive_phy() {
        d.phy_cmd_ready=15;d.phy_cpl_valid=d.phy_cpl_write=d.phy_cpl_error=0;
        for(unsigned l=0;l<lanes;++l) {
            d.phy_cpl_token[l]=0;pack(d.phy_cpl_rcode[l],Code{});
            const auto m=lane_owner[l];
            if(m==Medias)continue;
            const auto& q=slot[m];
            if(!q.cas||q.physical||q.due>cycle||(m==Posted&&!release_write))continue;
            d.phy_cpl_valid|=1u<<l;d.phy_cpl_token[l]=q.physical_token;
            if(m==Posted) {
                d.phy_cpl_write|=1u<<l;
                if(failed())d.phy_cpl_error|=1u<<l;
            } else pack(d.phy_cpl_rcode[l],q.snapshot);
        }
    }

    void front(Edge& e) {
        need(d.configuration_ok&&d.windows_ok&&d.cache_profile_ok&&d.write_profile_ok&&
             !d.cache_protocol_fault&&!d.write_protocol_fault&&!d.slice_protocol_fault&&!d.slice_parked&&
             !d.refresh_overdue&&!d.phy_protocol_fault&&!d.guard_protocol_fault&&!d.lane_guard_protocol_fault&&
             !d.router_protocol_fault&&!d.span_protocol_fault&&!d.patrol_protocol_fault,
             "unexpected configured profile, reader/writer/guard/PHY diagnostic or global park from local error");
        need(d.storage_format==rs_format&&bool(d.media_open)==(formats==1&&mode!=Wrong)&&
             bool(d.media_format_fault)==(formats==1&&mode==Wrong)&&bool(d.media_format_ready)==!formats&&
             bool(d.format_take)==bool(d.media_format_valid&&d.media_format_ready),
             "shared registered one-shot format qualification disagrees with original declaration");
        e.format=d.format_take;
        if(e.format)need(!formats&&!d.media_open&&d.media_format==(mode==Wrong?0u:rs_format),
                         "one-shot accepted wrong declared mode or accepted after opening");
        need(!d.span_busy&&!d.span_take&&!d.span_rsp_valid&&!d.child_run_valid&&!d.scrub_req_valid,
             "unrequested maintenance created data operations");
        if(!d.media_open) {
            need(!d.posted_ready&&!d.posted_take&&!d.write_owner_busy&&!d.audit_valid&&
                 !d.posted_mem_req_valid&&!d.posted_mem_rsp_valid&&!d.get_ready&&!d.cache_rsp_valid&&
                 !d.cache_slice_req_fire&&!d.cache_slice_rsp_fire&&!d.cache_fill_req_fire&&!d.cache_fill_rsp_fire&&
                 !d.cache_mem_req_valid&&!d.cache_mem_rsp_valid&&!d.cache_fill_debt&&!d.cache_slc_lookup_take&&
                 !d.cache_slc_fill_fire&&!d.cache_slc_rsp_fire&&!d.cache_slc_bank_write&&!d.cache_slc_bank_read&&
                 !d.cache_dir_update&&!d.fg_req_valid&&!d.fg_rsp_valid&&!d.native_req_valid&&!d.native_rsp_valid,
                 "cold shared domain fabricated data ownership, stock work, audit or backing/PHY return");
            for(unsigned l=0;l<lanes;++l)need(!d.lane_req_valid[l],"closed format leaked true guarded lane offer");
            if(d.get_valid)++cold_read_hold;
            if(d.posted_valid)++cold_write_hold;
        }
        if(write_owed()) {
            need(write_owned&&!d.audit_valid&&!d.posted_mem_rsp_valid&&!d.posted_take&&
                 !bit(d.phy_cpl_valid,stripe(waddr))&&!slot[Posted].native_rsp&&backing[Posted]==init[Posted],
                 "withheld actual physical write appeared durable or produced held/accepted audit");
            ++write_hold;
        }
    }
    void write_boundary(Edge& e) {
        need(bool(d.posted_valid)==(old_posted||younger_offer)&&(!old_posted||!younger_offer)&&
             bool(d.posted_take)==bool(d.posted_valid&&d.posted_ready)&&
             bool(d.write_owner_busy)==write_owned,"actual posted input or owned state disobeyed its exact two-party shape");
        if(d.posted_valid) {
            need(d.posted_id==(old_posted?equal_id:fresh_id)&&d.posted_addr==(old_posted?waddr:fresh_addr)&&
                 d.posted_write&&!d.posted_poison&&d.posted_partition==write_part&&d.posted_strobe==full&&
                 unpack<64>(d.posted_data)==(old_posted?posted_data:fresh_data),"held actual posted request changed shape");
        }
        if(write_owned||d.write_parked)need(!d.posted_ready,"new writer displaced its own held work or bypassed local park");
        if(younger_offer&&d.write_parked&&!d.posted_ready)++parked_block;
        e.posted=d.posted_take;
        if(e.posted)need(old_posted&&d.media_open&&!posted_takes&&!write_owned&&!d.write_parked&&mode!=Wrong,
                         "new owner bypassed old debt, wrong format, or parked state");
        if(d.posted_mem_req_valid) {
            need(write_owned&&!slot[Posted].typed_req&&d.posted_mem_req_write&&!d.posted_mem_req_poison&&
                 d.posted_mem_req_id==equal_id&&d.posted_mem_req_addr==waddr&&d.posted_mem_req_partition==write_part&&
                 d.posted_mem_req_strobe==full&&unpack<64>(d.posted_mem_req_data)==posted_data,
                 "actual low P97 request lost exact saved typed WRITE identity, full beat or bytes");
            e.typed_req[Posted]=d.posted_mem_req_ready;
        }
        if(d.posted_mem_rsp_valid) {
            const auto& q=slot[Posted];
            need(write_owned&&q.typed_req&&q.guard_rsp&&q.native_rsp&&q.physical&&!q.typed_rsp&&
                 d.posted_mem_rsp_id==equal_id&&d.posted_mem_rsp_addr==waddr&&
                 bool(d.posted_mem_rsp_error)==failed()&&bool(d.posted_mem_rsp_poison)==failed()&&
                 unpack<64>(d.posted_mem_rsp_data)==Beat{}&&d.posted_mem_rsp_ready,
                 "matching real slot0 terminal lost original full address/ID or did not equal physical WRITE disposition");
            e.typed_rsp[Posted]=true;
        }
        if(held_audit)need(d.audit_valid,"actual held writer audit withdrew");
        if(d.audit_valid) {
            const Audit got{d.audit_txn_id,d.audit_addr,d.audit_partition,d.audit_strobe,d.audit_status};
            need(write_owned&&slot[Posted].typed_rsp&&!write_audits&&
                 got==Audit{equal_id,waddr,write_part,full,failed()?BACKING_ERROR:CLEAN_ACK}&&
                 (!held_audit||*held_audit==got)&&bool(d.write_parked)==failed()&&
                 backing[Posted]==(failed()?init[Posted]:posted_code),
                 "held writer audit became synthetic, changed matched status, or park/store semantics");
            e.audit=got;
            e.audit_fire=d.audit_ready;
            if(!e.audit_fire)++audit_hold;
        }
    }

    void read_boundary(Edge& e) {
        need(bool(d.get_valid)==read_offer.has_value(),"test withdrew authentic held GETS");
        if(active)need(!d.get_ready,"overwrote accepted original still-live stock or held response");
        if(read_offer) {
            const auto t=*read_offer;
            need(d.get_txn_id==cache_id[t]&&d.get_addr==cache_addr[t]&&!get_state[t].admitted,
                 "original held GETS ID or full-width address changed");
            if(mode!=Wrong)need(d.get_ready&&d.media_open&&!active,
                                "quiet independent reader lost real READY to another client's live debt, audit or park");
            if(d.get_ready) {
                need(!active&&d.media_open&&mode!=Wrong,"wrong domain or source accepted cache GETS");
                e.cache_req=t;
            }
        }
        if(d.cache_slice_req_fire) {
            const auto t=active?active:e.cache_req;
            need(t&&!get_state[*t].stock&&(get_state[*t].admitted||e.cache_req==t),
                 "true original stock request did not match actual previously captured qualifying GETS");
            e.stock_req=true;
        }
        if(held_read)need(d.cache_rsp_valid,"actual original held cache result withdrew");
        if(d.cache_rsp_valid) {
            need(active.has_value(),"original stock result lacked true accepted owner");
            const auto t=*active;const auto& q=get_state[t];
            const CacheHead got{d.cache_rsp_id,d.cache_rsp_op,d.cache_rsp_state,d.cache_rsp_sector_mask,
                d.cache_rsp_src,d.cache_rsp_dst,d.cache_rsp_addr,unpack<64>(d.cache_rsp_data),
                bool(d.cache_rsp_local_reject),bool(d.cache_rsp_dirty),bool(d.cache_rsp_ecc_ce),
                bool(d.cache_rsp_ecc_ue),bool(d.cache_rsp_poison)};
            const CacheHead want{cache_id[t],t==Warm?DATA_S:DATA_E,t==Warm?MOESI_S:MOESI_E,
                1,src,dst,cache_addr[t],value[image(t)],false,false,false,false,false};
            need(q.admitted&&q.stock&&q.lookup_result&&!q.retired&&got==want&&(!held_read||*held_read==got),
                 "actual original clean cache tuple changed data/ID/address/state or acquired unrelated writer error");
            if(t==Warm)need(q.bank&&q.bank_ack&&!q.fill&&read_lower_takes==1&&read_lower_results==1,
                            "same-address new-ID read was not the authentic warm stock cache result");
            else need(q.fill&&q.bank_ack&&q.slc_fill_rsp&&slot[image(t)].typed_rsp,
                      "cold DATA_E preceded actual lower payment or genuine stock bank refill");
            if(t==First||t==Warm) {
                if(mode==Mounted)need(write_owed()&&!slot[Posted].typed_rsp&&!d.audit_valid,
                                      "A or genuine warm stock result waited until old physical WRITE was paid");
                else need(failed_audit_held()&&d.write_parked&&write_owned&&d.audit_valid&&!d.audit_ready,
                          "genuine A/warm read did not actually progress under held matched writer-only failure audit");
            } else if(mode==Mounted) {
                need(held_audit&&write_owned&&!write_audits&&d.audit_valid&&!d.audit_ready,
                     "distinct cold B did not really complete while actual positive original write audit was held");
            } else {
                need(write_audits==1&&!write_owned&&d.write_parked&&younger_offer&&!d.posted_ready,
                     "reader did not make genuine progress after acknowledged writer failure and while newer write was denied");
            }
            if(t==First&&!d.cache_rsp_ready)++first_data_hold;
            e.cache_head=got;e.cache_pay=d.cache_rsp_ready;
        }
        e.stock_rsp=d.cache_slice_rsp_fire;
        need(e.stock_rsp==e.cache_pay,"frozen original cache did not pay on its exact public response edge");

        const bool req=d.cache_mem_req_valid&&d.cache_mem_req_ready;
        const bool rsp=d.cache_mem_rsp_valid&&d.cache_mem_rsp_ready;
        need(bool(d.cache_fill_req_fire)==req&&bool(d.cache_fill_rsp_fire)==rsp&&
             bool(d.cache_fill_debt)==reader_debt(),"actual stock P97 slot1 edges and owed typed fill mismatch");
        if(d.cache_mem_req_valid) {
            need(active&&record(*active)!=Medias&&get_state[*active].lookup_result,
                 "cache refill arose from warm hit or missing genuine prior SLC lookup");
            const auto m=record(*active);const auto& q=request[m];
            need(!slot[m].typed_req&&!reader_debt()&&!d.cache_mem_req_write&&!d.cache_mem_req_poison&&
                 d.cache_mem_req_id==q.id&&d.cache_mem_req_addr==q.addr&&d.cache_mem_req_partition==read_part&&
                 !d.cache_mem_req_wstrb&&unpack<64>(d.cache_mem_req_wdata)==Beat{},
                 "actual scoped stock slot1 request crossed writer window or lost exact canonical read shape");
            e.typed_req[m]=req;
        }
        if(d.cache_mem_rsp_valid) {
            need(active&&record(*active)!=Medias,"typed reader result had no actually owned qualifying stock miss");
            const auto m=record(*active);const auto& q=request[m];const auto& s=slot[m];
            need(s.typed_req&&s.guard_rsp&&s.physical&&s.native_rsp&&!s.typed_rsp&&
                 d.cache_mem_rsp_id==q.id&&d.cache_mem_rsp_addr==q.addr&&
                 !d.cache_mem_rsp_error&&!d.cache_mem_rsp_poison&&unpack<64>(d.cache_mem_rsp_data)==value[m]&&
                 d.cache_mem_rsp_ready&&!d.posted_mem_rsp_valid&&!d.posted_mem_rsp_ready,
                 "slot1 result lost actual owned READY/data or used the other client's registered terminal");
            e.typed_rsp[m]=rsp;
        }
    }
    void stock(Edge& e) {
        if(d.cache_slc_lookup_take) {
            need(active&&!slc&&get_state[*active].stock&&!get_state[*active].lookup,
                 "frozen SLC took lookup without exact original stock request");
            e.slc=Slc{*active,false};
        }
        if(d.cache_slc_fill_fire) {
            need(active&&record(*active)!=Medias&&!slc&&!e.slc,"initial stock cold fill did not follow matched lookup state");
            const auto t=*active;
            need(get_state[t].lookup_result&&!get_state[t].fill&&slot[image(t)].typed_rsp&&
                 d.cache_slc_fill_addr==cache_addr[t]&&unpack<64>(d.cache_slc_fill_data)==value[image(t)],
                 "actual accepted stock fill lost its original pinned range/data or used unpaid backing");
            e.slc=Slc{t,true};
        }
        if(d.cache_slc_bank_write||d.cache_slc_bank_read) {
            need(slc&&!get_state[slc->job].bank&&
                 bool(d.cache_slc_bank_write)==slc->fill&&bool(d.cache_slc_bank_read)==!slc->fill&&
                 (slc->fill||slc->job==Warm),"unexpected or unowned stock data-bank command");
            e.bank=true;
        }
        if(d.cache_slc_bank_write_ack||d.cache_slc_bank_read_ack) {
            need(slc&&get_state[slc->job].bank&&!get_state[slc->job].bank_ack&&
                 bool(d.cache_slc_bank_write_ack)==slc->fill&&bool(d.cache_slc_bank_read_ack)==!slc->fill,
                 "actual registered stock bank result preceded its exact physical owned command");
            e.bank_ack=true;
        }
        if(d.cache_slc_rsp_fire) {
            need(slc&&active==slc->job,"observed SLC result had no exact previously accepted stock command");
            const auto job=slc->job;const bool warm=!slc->fill&&job==Warm, has_data=warm||slc->fill;
            need(d.cache_slc_rsp_id==cache_id[job]&&bool(d.cache_slc_rsp_hit)==warm&&
                 unpack<64>(d.cache_slc_rsp_data)==(has_data?value[image(job)]:Beat{})&&
                 (!has_data||get_state[job].bank_ack),
                 "original SLC command result was not from the observed exact cold fill, true miss or warm data-bank hit");
            e.slc_rsp=true;
        }
        if(d.cache_dir_update)need(active&&get_state[*active].stock&&d.cache_dir_addr==cache_addr[*active]&&
                                   d.cache_dir_state!=DIR_POISON,
                                   "reader-only directory saw another address or was poisoned by low writer/media error");
    }

    std::optional<Media> fg_owner(unsigned c) const {
        if(c==writer&&write_owned&&slot[Posted].typed_req&&!slot[Posted].typed_rsp)return Posted;
        if(c==reader&&active) {
            const auto m=record(*active);
            if(m!=Medias&&slot[m].typed_req&&!slot[m].typed_rsp)return m;
        }
        return std::nullopt;
    }
    void fabric(Edge& e) {
        for(unsigned c=0;c<2;++c) {
            if(bit(d.fg_req_valid,c)) {
                const auto owned=fg_owner(c);
                need(owned.has_value(),"actual foreground guard offer lacks genuine typed slot owner");
                const auto m=*owned;const auto& r=request[m];
                need(!slot[m].guard_escrow&&d.fg_req_beat[c]==r.addr/64&&d.fg_req_tag[c]==r.id&&
                     bit(d.fg_req_write,c)==r.wr&&d.fg_req_strobe[c]==(r.wr?full:0)&&
                     unpack<64>(d.fg_req_data[c])==(r.wr?posted_data:Beat{}),
                     "real lower dedicated namespace lost exact 26-bit address/op/equal tag or original mask/data");
                e.escrow[m]=bit(d.fg_req_ready,c);
            }
            if(bit(d.fg_rsp_valid,c)) {
                const auto owned=fg_owner(c);
                need(owned.has_value(),"actual lower result did not belong to existing reader or writer");
                const auto m=*owned;const auto& r=request[m];const auto& q=slot[m];
                need(q.guard&&q.physical&&q.native_rsp&&!q.guard_rsp&&d.fg_rsp_tag[c]==r.id&&
                     bit(d.fg_rsp_write,c)==r.wr&&bit(d.fg_rsp_error,c)==(r.wr&&failed())&&
                     !bit(d.fg_rsp_corrected,c)&&unpack<64>(d.fg_rsp_data[c])==native_value(m),
                     "dedicated lower terminal crossed actual distinct same-tag scopes or lost matching physical status");
                e.guard_rsp[m]=bit(d.fg_rsp_ready,c);
            }
        }
        for(unsigned l=0;l<lanes;++l) {
            const unsigned v=d.lane_req_valid[l],take=v&d.lane_req_ready[l];
            need(!(v&~3u)&&!(take&(take-1)),"actual lane admitted unexpected maintenance or multiple owner offers");
            for(unsigned c=0;c<2;++c)if(bit(v,c)) {
                const auto owned=fg_owner(c);
                need(owned.has_value(),"real banked router exposed unowned old request");
                const auto m=*owned;const auto& r=request[m];const auto& q=slot[m];
                need(q.guard_escrow&&q.escrow_at<cycle&&!q.guard&&stripe(r.addr)==l&&
                     d.lane_req_local[l][c]==local(r.addr)&&d.lane_req_op[l][c]==(r.wr?WRITE:READ)&&
                     d.lane_req_tag[l][c]==r.id,"true lower lane did not match original registered owner, beat or direction");
                e.lane_guard[m]=bit(take,c);
            }
            const auto m=lane_owner[l];
            if(bit(d.native_req_valid,l)) {
                need(m!=Medias,"unexpected native lane without configured media transaction");
                const auto& r=request[m];const auto& q=slot[m];
                need(q.guard&&!q.native&&d.native_req_beat[l]==local(r.addr)&&bit(d.native_req_write,l)==r.wr&&
                     unpack<64>(d.native_req_data[l])==(r.wr?posted_data:Beat{}),
                     "true native offer escaped owned local guard, exact write data or address");
                if(m==UpperA&&mode==Mounted)need(write_owed()&&slot[Posted].typed_req,
                                               "actual same-ID native A was not independent during matched W debt");
                if(bit(d.native_req_ready,l))e.native[m]=unsigned(d.native_req_tag[l]);
            }
            if(bit(d.native_rsp_valid,l)) {
                need(m!=Medias,"unowned lane returned native response");
                const auto& r=request[m];const auto& q=slot[m];
                need(q.native&&q.cas&&q.physical&&!q.native_rsp&&d.native_rsp_tag[l]==q.native_tag&&
                     bit(d.native_rsp_write,l)==r.wr&&!bit(d.native_rsp_corrected,l)&&
                     bit(d.native_rsp_error,l)==(r.wr&&failed())&&unpack<64>(d.native_rsp_data[l])==native_value(m),
                     "true native response did not preserve matched direction/tag, read data or writer-only failure");
                e.native_rsp[m]=bit(d.native_rsp_ready,l);
            }
        }
    }

    void phy(Edge& e) {
        for(unsigned l=0;l<lanes;++l) {
            const auto m=lane_owner[l];
            if(bit(d.phy_cmd_valid&d.phy_cmd_ready,l)) {
                const unsigned op=d.phy_cmd_op[l],b=d.phy_cmd_bank[l],r=d.phy_cmd_row[l],c=d.phy_cmd_col[l];
                const unsigned tok=d.phy_cmd_token[l];
                const auto code=unpack<72>(d.phy_cmd_wcode[l]);
                need(b<8&&op<=Ref,"unknown physical opcode or bank");
                const auto open=row[l][b];
                if(op==Rd||op==Wr) {
                    need(d.media_open&&m!=Medias&&slot[m].native&&!slot[m].cas&&open&&*open==r,
                         "actual physical CAS lacked already accepted native or actual open bank/model row");
                    const auto& s=request[m];
                    need(((Wide(r)*8+b)*64+c)*256+64*l==s.addr&&s.wr==(op==Wr)&&
                         backing[m]==init[m]&&code==(s.wr?posted_code:Code{}),
                         "physical CAS lost full low/high address, expected entire encoded word or committed too early");
                    const auto snapshot=s.wr?code:backing[m];
                    e.cas[m]=Cas{tok,snapshot};
                } else {
                    need(!tok&&code==Code{},"maintenance got a data token or write codeword");
                    if(op==Act){need(!open,"true ACT into open modeled bank");e.act_bank[l]=b;e.act_row[l]=r;}
                    else if(op==Pre){need(open.has_value(),"actual PRE into closed modeled bank");e.pre_bank[l]=b;}
                    else {need(!open,"actual REF into open modeled bank");e.ref[l]=true;}
                }
            }
            if(bit(d.phy_cpl_valid,l)) {
                need(m!=Medias&&bit(d.phy_cpl_ready,l),"true physical completion lacked owning lane or acceptance");
                const auto& q=slot[m];const auto& s=request[m];
                need(q.cas&&!q.physical&&q.due<=cycle&&d.phy_cpl_token[l]==q.physical_token&&
                     bit(d.phy_cpl_write,l)==s.wr&&bit(d.phy_cpl_error,l)==(s.wr&&failed())&&
                     unpack<72>(d.phy_cpl_rcode[l])==(s.wr?Code{}:q.snapshot),
                     "actual accepted PHY return missed original exact token, direction, or independent codeword");
                e.physical[m]=true;
            }
        }
    }

    void commit(const Edge& e) {
        if(e.format){++formats;d.media_format_valid=0;}
        if(e.posted){old_posted=false;d.posted_valid=0;write_owned=true;++posted_takes;}
        if(e.audit&&!e.audit_fire)held_audit=e.audit;
        if(e.audit_fire){held_audit.reset();write_owned=false;++write_audits;}
        if(e.cache_req) {
            active=e.cache_req;get_state[*active].admitted=true;read_offer.reset();d.get_valid=0;++cache_takes;
        }
        if(e.stock_req){get_state[*active].stock=true;++stock_takes;}
        if(e.stock_rsp)++stock_results;
        if(e.cache_head&&!e.cache_pay)held_read=e.cache_head;
        if(e.cache_pay) {
            const auto t=*active;
            if(mode==Mounted) {
                if(t==First)++a_before_write;
                if(t==Warm)++warm_before_write;
                if(t==Other)++good_audit_peer;
            } else if(t==Other)++after_bad_peer;
            else ++bad_audit_peer;
            get_state[t].retired=true;active.reset();held_read.reset();++cache_results;
        }
        if(e.slc) {
            slc=e.slc;
            if(slc->fill){++fills;get_state[slc->job].fill=true;}
            else get_state[slc->job].lookup=true;
        }
        if(e.bank) {
            get_state[slc->job].bank=true;
            if(slc->fill)++bank_writes;else ++bank_reads;
        }
        if(e.bank_ack) {
            get_state[slc->job].bank_ack=true;
            if(slc->fill)++bank_write_acks;else ++bank_read_acks;
        }
        if(e.slc_rsp) {
            const auto t=slc->job;
            if(slc->fill)get_state[t].slc_fill_rsp=true;
            else {
                get_state[t].lookup_result=true;
                if(t==Warm)++slc_hits;else ++slc_misses;
            }
            slc.reset();
        }
        for(unsigned i=0;i<Medias;++i) {
            auto& q=slot[i];
            if(e.typed_req[i]){
                q.typed_req=true;
                if(i==Posted)++write_lower_takes;else ++read_lower_takes;
            }
            if(e.escrow[i]){q.guard_escrow=true;q.escrow_at=cycle;++guard_inputs;}
            if(e.lane_guard[i]){q.guard=true;++lane_admits;}
            if(e.native[i]){q.native=true;q.native_tag=*e.native[i];}
            if(e.cas[i]) {
                const auto& c=*e.cas[i];
                q.cas=true;q.physical_token=c.token;q.due=cycle+4;q.snapshot=c.snapshot;
                if(i==Posted)++phy_writes;else ++phy_reads;
            }
            if(e.physical[i]) {
                q.physical=true;++phy_pays;
                if(i==Posted) {
                    if(failed())++phy_errors;
                    // Only a matched successful return updates this modeled
                    // store. It does not predict actual media rollback.
                    else backing[i]=q.snapshot;
                }
            }
            if(e.native_rsp[i]){q.native_rsp=true;++native_results;}
            if(e.guard_rsp[i]){q.guard_rsp=true;++guard_results;}
            if(e.typed_rsp[i]) {
                q.typed_rsp=true;
                if(i==Posted)++write_lower_results;else ++read_lower_results;
            }
        }
        for(unsigned l=0;l<lanes;++l) {
            if(e.act_bank[l])row[l][*e.act_bank[l]]=e.act_row[l];
            if(e.pre_bank[l])row[l][*e.pre_bank[l]].reset();
            if(e.ref[l]&&mode==Wrong&&formats&&!e.format)++refs[l];
        }
    }
    void tick() {
        need(cycle<5300,"bounded actual mounted stock/posted shared-domain witness exhausted");
        d.clk=0;drive_phy();d.eval();
        Edge e;
        if(!d.reset){front(e);write_boundary(e);read_boundary(e);stock(e);fabric(e);phy(e);}
        d.clk=1;d.eval();
        if(!d.reset)commit(e);
        ++cycle;
        d.clk=0;drive_phy();d.eval();
    }
    void reset() {
        d.clk=0;d.reset=1;d.media_format_valid=d.media_format=0;
        d.get_valid=d.get_txn_id=d.get_addr=d.cache_rsp_ready=0;
        d.posted_valid=d.posted_id=d.posted_addr=d.posted_write=d.posted_poison=0;
        d.posted_strobe=d.posted_partition=d.audit_ready=0;pack(d.posted_data,Beat{});
        d.foreground_busy_hint=d.span_run_valid=d.span_rsp_ready=0;
        d.span_run_tag=d.span_run_start_addr=d.span_run_end_addr=0;
        d.span_run_max_attempts=d.span_run_max_lane_cycles=d.span_run_gap_cycles=0;
        seed();step(6);d.reset=0;tick();
    }
    void mount_good() {
        d.media_format=rs_format;d.media_format_valid=1;
        until([&]{return d.media_open;},"correct trusted declaration did not register");
    }
    void submit_write(bool later=false) {
        need(!old_posted&&!younger_offer&&!d.posted_valid,"test tried replacing immutable posted pending tuple");
        old_posted=!later;younger_offer=later;d.posted_valid=1;d.posted_write=1;d.posted_poison=0;
        d.posted_id=later?fresh_id:equal_id;d.posted_addr=later?fresh_addr:waddr;d.posted_partition=write_part;
        d.posted_strobe=full;pack(d.posted_data,later?fresh_data:posted_data);
    }
    void submit_read(Get t) {
        need(!read_offer&&!active&&!d.get_valid&&!get_state[t].admitted,"test tried to replace held original GETS");
        if(mode!=Wrong)need(d.get_ready&&d.media_open&&!d.cache_rsp_valid&&!d.cache_fill_debt,
                            "reader not independently ready in selected quiet qualified offer window");
        read_offer=t;d.get_valid=1;d.get_txn_id=cache_id[t];d.get_addr=cache_addr[t];
    }
    void read_and_pay(Get t,unsigned hold) {
        submit_read(t);
        until([&]{return active==t&&held_read.has_value();},"actual selected independent stock response never became valid");
        step(hold);d.cache_rsp_ready=1;tick();d.cache_rsp_ready=0;
        need(get_state[t].retired&&!active&&!held_read,"actual selected stable stock result did not pay exact client");
    }
    void pay_audit() {
        until([&]{return write_owned&&held_audit.has_value();},"exact typed WRITE did not produce its own held audit");
        d.audit_ready=1;tick();d.audit_ready=0;
        need(write_audits==1&&!write_owned&&!held_audit,"actual old writer audit did not pay the correct retained slot");
    }

    void posted_start() {
        phase="registered format and accepted authentic lower-slot physical WRITE";
        mount_good();submit_write();
        until([&]{return write_owed();},"actual independent low WRITE CAS was never booked");
        need(write_owned&&posted_takes==1&&write_lower_takes==1&&!write_lower_results&&!write_audits&&
             slot[Posted].guard&&phy_writes==1&&phy_reads==0&&!held_audit&&!d.audit_valid,
             "new posted transfer or real WRITE CAS was confused with downstream physical/audit completion");
    }
    void mounted() {
        posted_start();
        if(mode==Mounted) {
            phase="same-opaque-ID A true stock miss and new-ID warm RAM hit while actual low W remains owed";
            read_and_pay(First,8);read_and_pay(Warm,5);
            need(a_before_write==1&&warm_before_write==1&&write_owed()&&read_lower_takes==1&&
                 write_lower_results==0&&!write_audits&&read_lower_results==1&&fills==1&&
                 bank_write_acks==1&&bank_read_acks==1&&phy_reads==1&&backing[Posted]==init[Posted],
                 "cold/same-ID and warm cache work did not really pass an older physical WRITE's outstanding debt");

            phase="actual W pay, separate clean audit held while other original stock cache B miss completes";
            release_write=true;
            until([&]{return held_audit.has_value();},"true low matched WRITE outcome did not produce exact held audit");
            need(slot[Posted].physical&&slot[Posted].typed_rsp&&backing[Posted]==posted_code&&
                 held_audit->status==CLEAN_ACK&&!write_audits,"actual clean modeled store/typed outcome was not distinct from hold");
            read_and_pay(Other,6);
            need(good_audit_peer==1&&held_audit&&d.audit_valid&&write_owned&&!write_audits,
                 "actual B data or old independent audit did not retain separate owner/ready");
            pay_audit();
        } else {
            phase="real matched WRITE error with own held typed BACKING_ERROR/park; no global poison";
            step(8);release_write=true;
            until([&]{return held_audit.has_value();},"true matching media WRITE error did not yield a real held original audit");
            need(slot[Posted].physical&&slot[Posted].typed_rsp&&held_audit->status==BACKING_ERROR&&
                 d.write_parked&&d.write_owner_busy&&backing[Posted]==init[Posted]&&!write_audits,
                 "matching low WRITE error did not locally park with its retained genuine audit");
            submit_write(true);
            phase="reader original A miss and authentic warm RAM hit while matched error audit is held";
            read_and_pay(First,8);read_and_pay(Warm,5);
            need(bad_audit_peer==2&&held_audit&&write_owned&&!write_audits&&younger_offer&&d.write_parked&&
                 read_lower_takes==1&&bank_read_acks==1,"old held failed writer incorrectly restricted actual cache response");
            pay_audit();

            phase="posted writer irrevocably parked; real B miss while new legal raw W stays denied";
            read_and_pay(Other,6);
            need(after_bad_peer==1&&d.write_parked&&!d.write_owner_busy&&younger_offer&&d.posted_valid&&
                 !d.posted_ready&&parked_block>=12,"cache did not independently finish after exact prior audit when writer stayed parked");
        }
        step(8);
        auto wanted=init;
        if(mode==Mounted)wanted[Posted]=posted_code;
        need(formats==1&&posted_takes==1&&write_lower_takes==1&&write_lower_results==1&&write_audits==1&&
             cache_takes==3&&stock_takes==3&&cache_results==3&&stock_results==3&&
             read_lower_takes==2&&read_lower_results==2&&guard_inputs==3&&guard_results==3&&lane_admits==3&&
             phy_reads==2&&phy_writes==1&&phy_pays==3&&phy_errors==unsigned(failed())&&native_results==3&&
             fills==2&&bank_writes==2&&bank_write_acks==2&&bank_reads==1&&bank_read_acks==1&&
             slc_hits==1&&slc_misses==2&&write_hold>=8&&first_data_hold>=8&&audit_hold>=8&&backing==wanted&&
             !active&&!read_offer&&!held_read&&!slc&&!write_owned&&!held_audit&&!d.audit_valid&&!d.cache_rsp_valid&&
             bool(d.write_parked)==failed(),
             "final stock, posted, guarded lane, modeled physical write or original held audit accounting changed");
        for(unsigned t=0;t<Gets;++t) {
            const auto& q=get_state[t];
            need(q.admitted&&q.stock&&q.lookup&&q.lookup_result&&q.bank&&q.bank_ack&&q.retired&&
                 q.fill==(t!=Warm)&&q.slc_fill_rsp==q.fill,"a stock accepted request omitted exact bank/return lineage");
        }
        for(const auto& q:slot)need(q.typed_req&&q.guard_escrow&&q.guard&&q.native&&q.cas&&q.physical&&q.native_rsp&&
                                  q.guard_rsp&&q.typed_rsp,"a scoped native physical event lacked its actual port/typed provenance");
        std::cout<<"PASS l2_p2_clean_read_posted_write_"<<(failed()?"writer_media_error":"mounted")
                 <<" checks="<<checks<<" cycles="<<cycle<<" posted_takes="<<posted_takes
                 <<" write_p97_takes="<<write_lower_takes<<" write_p97_receipts="<<write_lower_results
                 <<" write_audits="<<write_audits<<" cache_takes="<<cache_takes<<" cache_receipts="<<cache_results
                 <<" stock_takes="<<stock_takes<<" stock_receipts="<<stock_results
                 <<" read_p97_takes="<<read_lower_takes<<" read_p97_receipts="<<read_lower_results
                 <<" slc_fills="<<fills<<" slc_write_acks="<<bank_write_acks<<" slc_read_acks="<<bank_read_acks
                 <<" slc_hits="<<slc_hits<<" slc_misses="<<slc_misses<<" a_before_write="<<a_before_write
                 <<" warm_before_write="<<warm_before_write<<" peer_while_clean_audit="<<good_audit_peer
                 <<" peer_while_failed_audit="<<bad_audit_peer<<" peer_after_failed_audit="<<after_bad_peer
                 <<" write_hold="<<write_hold<<" audit_hold="<<audit_hold<<" first_data_hold="<<first_data_hold
                 <<" parked_write_hold="<<parked_block<<" lane_admits="<<lane_admits<<" phy_reads="<<phy_reads
                 <<" phy_writes="<<phy_writes<<" phy_errors="<<phy_errors<<" native_returns="<<native_results<<'\n';
    }
    void wrong_first() {
        phase="wrong first format with authentic low posted WRITE and upper GETS both held";
        submit_write();submit_read(First);d.audit_ready=1;d.cache_rsp_ready=1;step(7);
        d.media_format=0;d.media_format_valid=1;
        until([&]{return d.media_format_fault;},"wrong accepted first format did not permanently close this mount");
        d.media_format=rs_format;d.media_format_valid=1;
        until([&]{return refs[0]&&refs[1]&&refs[2]&&refs[3];},"wrong format prevented authentic REF on a lane");
        step(8);
        need(formats==1&&d.media_format_fault&&d.media_format_valid&&d.media_format==rs_format&&
             !d.media_format_ready&&!d.media_open&&d.posted_valid&&old_posted&&d.get_valid&&read_offer==First&&
             cold_write_hold>=16&&cold_read_hold==cold_write_hold&&!posted_takes&&!write_lower_takes&&
             !write_lower_results&&!write_audits&&!cache_takes&&!stock_takes&&!stock_results&&!cache_results&&
             !read_lower_takes&&!lane_admits&&!phy_reads&&!phy_writes&&!native_results&&backing==init,
             "wrong mount captured genuine posted or stock debt, reopened, or changed modeled bytes");
        std::cout<<"PASS l2_p2_clean_read_posted_write_wrong_first checks="<<checks<<" cycles="<<cycle
                 <<" format_accepts="<<formats<<" held_posted="<<cold_write_hold<<" held_get="<<cold_read_hold
                 <<" posted_takes=0 cache_takes=0 write_audits=0 cache_receipts=0 phy_reads=0 phy_writes=0"
                 <<" ref0="<<refs[0]<<" ref1="<<refs[1]<<" ref2="<<refs[2]<<" ref3="<<refs[3]<<'\n';
        // Both immutable recorded offers and valid correct re-declaration
        // are still held until process exit.
    }
public:
    explicit Bench(Mode m):mode(m){}
    void run(){reset();if(mode==Wrong)wrong_first();else mounted();d.final();}
};
} // namespace

int main(int argc,char** argv) {
    Mode mode=Mounted;
    if(argc==2) {
        const std::string arg(argv[1]);
        if(arg=="--writer-media-error")mode=WriterError;
        else if(arg=="--wrong-first")mode=Wrong;
        else {std::cerr<<"unknown P100 mode\n";return 2;}
    } else if(argc!=1)return 2;
    Verilated::commandArgs(argc,argv);
    try{Bench b(mode);b.run();return 0;}
    catch(const std::exception& e){std::cerr<<"FAIL l2_p2_clean_read_posted_write "<<e.what()<<'\n';return 1;}
}

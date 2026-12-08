// SPDX-License-Identifier: Apache-2.0
// Exact modeled RS1 backing with a live frozen L2 slice. No forced internal
// acknowledgement, writeback receipt, routed client, or fallback memory.
#include "Vtb_l2_p2_guarded_clean_fill_top.h"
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
using Addr=std::uint64_t;
using Beat=std::array<Byte,64>;
using Code=std::array<Byte,72>;

constexpr unsigned lanes=4, rs_format=1, src=0,dst=3,cache_part=6,peer_part=1;
constexpr unsigned equal_id=0xa6, read=0;
constexpr unsigned DATA_S=1, DATA_E=2, ERR=12, I=0, S=1, E=2, dir_poison=21;
constexpr Addr a=0xffffff80ULL,b=0xffffff00ULL,p=0x2040ULL,alias_a=0x1ffffff80ULL;
constexpr bool bit(Addr m,unsigned i){return (m>>i)&1u;}
constexpr unsigned stripe(Addr x){return unsigned((x>>6)&3u);}
constexpr unsigned local(Addr x){return unsigned(x>>8);}
static_assert(stripe(a)==2&&stripe(b)==0&&stripe(p)==1&&local(a)==0xffffff&&local(b)==0xffffff);
static_assert(a%128==0&&b%128==0&&a/128!=b/128&&(alias_a&0xffffffffULL)==a);

enum Get : unsigned {First, Repeat, BadMedia, Upper, Misaligned, HighAlias, Gets};
struct Request {
    Addr addr;
    unsigned id,op,grant,sector;
    bool local_reject,poison;
};
constexpr std::array<Request,Gets> get{{
    {a,equal_id,DATA_E,E,1,false,false},
    {a,0xa7,DATA_S,S,1,false,false},
    {b,0x72,ERR,I,1,false,true},
    {a+64,0x81,ERR,I,0,true,false},
    {a+8,0x82,ERR,I,0,true,false},
    {alias_a,0x83,ERR,I,0,true,false},
}};
enum Media : unsigned {Hot, Fault, Peer, Medias};
struct MediaSpec {Addr addr;unsigned id;bool fail;};
constexpr std::array<MediaSpec,Medias> cfg{{
    {a,equal_id,false},{b,get[BadMedia].id,true},{p,equal_id,false},
}};
constexpr std::array<Media,lanes> lane_owner{Fault,Peer,Hot,Medias};
enum Phy : unsigned {Act,Pre,Rd,Wr,Ref};
enum SLC : unsigned {ColdLookup, WarmLookup, ErrorLookup, Fill};

template<std::size_t N,class T> std::array<Byte,N> unpack(const T& p) {
    std::array<Byte,N> out{};
    for(unsigned i=0;i<N;++i)out[i]=Byte(p[i/4]>>(8*(i%4)));
    return out;
}
template<class T,std::size_t N> void pack(T& p,const std::array<Byte,N>& a) {
    static_assert(N%4==0);
    for(unsigned w=0;w<N/4;++w) {
        std::uint32_t value=0;
        for(unsigned b=0;b<4;++b)value|=std::uint32_t(a[4*w+b])<<(8*b);
        p[w]=value;
    }
}

// Independent P82/P97 zero-syndrome reference, not the RTL encoder recurrence.
Byte mul(Byte a,Byte b) {
    unsigned x=a,y=b,out=0;
    while(y){if(y&1)out^=x;y>>=1;x<<=1;if(x&256)x^=0x11d;}
    return Byte(out);
}
Byte power(Byte a,unsigned n) {
    Byte r=1;
    while(n){if(n&1)r=mul(r,a);a=mul(a,a);n>>=1;}
    return r;
}
Code encode(const Beat& data) {
    Code code{};
    std::copy(data.begin(),data.end(),code.begin());
    for(unsigned l=0;l<2;++l) {
        std::array<std::array<Byte,5>,4> augmented{};
        for(unsigned r=0;r<4;++r) {
            const auto root=power(2,r+1);
            for(unsigned x=0;x<32;++x)augmented[r][4]^=mul(data[2*x+l],power(root,35-x));
            for(unsigned j=0;j<4;++j)augmented[r][j]=power(root,3-j);
        }
        for(unsigned col=0;col<4;++col) {
            unsigned row=col;
            while(row<4&&!augmented[row][col])++row;
            if(row==4)throw std::logic_error("independent RS1 system is singular");
            std::swap(augmented[col],augmented[row]);
            const Byte inv=power(augmented[col][col],254);
            for(auto& x:augmented[col])x=mul(x,inv);
            for(unsigned r=0;r<4;++r)if(r!=col) {
                const auto scale=augmented[r][col];
                for(unsigned j=0;j<5;++j)augmented[r][j]^=mul(scale,augmented[col][j]);
            }
        }
        for(unsigned j=0;j<4;++j)code[64+2*j+l]=augmented[j][4];
    }
    return code;
}
Beat pattern(unsigned seed) {
    Beat d{};
    std::uint32_t x=0xb197d32du^seed;
    for(auto& v:d){x^=x<<13;x^=x>>17;x^=x<<5;v=Byte(x>>11);}
    return d;
}

struct Head {
    unsigned id=0;
    Addr addr=0;
    Beat data{};
    bool err=false,poison=false;
    bool operator==(const Head&) const=default;
};
struct CacheHead {
    unsigned id=0,op=0,state=0,sector=0,src=0,dst=0;
    Addr addr=0;
    Beat data{};
    bool local_reject=false,dirty=false,ce=false,ue=false,poison=false;
    bool operator==(const CacheHead&) const=default;
};
struct GetState {
    bool admitted=false,stock=false,lookup=false,lookup_result=false,retired=false;
};
struct MediaState {
    bool record=false,escrow=false,guard=false,native=false,cas=false,phy=false,native_rsp=false,fg_rsp=false,typed=false;
    unsigned escrow_at=0,native_tag=0,phy_token=0,due=0;
    Code snapshot{};
};
struct Cas {Media media;unsigned token;Code snapshot;};

// Observers sample one pre-edge ledger. New ownership becomes durable
// only after the corresponding real clock edge has executed.
struct Edge {
    bool format=false,stock_req=false,stock_rsp=false,cache_pay=false,peer_take=false,peer_pay=false;
    bool fill_cmd=false,bank_write=false,bank_write_ack=false,bank_read=false,bank_read_ack=false;
    bool slc_rsp=false,dir_error=false;
    std::optional<Get> get_take;
    std::optional<Media> cache_mem_take,cache_mem_return;
    std::optional<SLC> slc_take;
    std::optional<CacheHead> cache_head;
    std::optional<Head> peer_head;
    std::array<bool,Medias> escrow{},guard{},phy_pay{},native_pay{},fg_pay{};
    std::array<std::optional<unsigned>,Medias> native_take{};
    std::array<std::optional<Cas>,lanes> cas{};
    std::array<std::optional<unsigned>,lanes> act_bank{},act_row{},pre_bank{};
    std::array<bool,lanes> ref{};
};

class Bench {
    Vtb_l2_p2_guarded_clean_fill_top d;
    const bool wrong;
    unsigned cycle=0,checks=0,formats=0,host_takes=0,host_results=0,stock_takes=0,stock_results=0;
    unsigned peer_takes=0,peer_results=0,peer_early=0,peer_hold=0,hot_hold=0,held_first=0,repeat_stall=0;
    unsigned fill_requests=0,fill_results=0,fill_cmds=0,fill_cmd_results=0,bank_writes=0,bank_write_acks=0;
    unsigned bank_reads=0,bank_read_acks=0,slc_hits=0,slc_misses=0,local_rejects=0,dir_errors=0;
    unsigned fg_takes=0,guard_takes=0,fg_results=0,phy_reads=0,phy_errors=0,phy_pays=0,native_results=0;
    unsigned cold_get_hold=0,cold_peer_hold=0;
    const char* phase="reset";
    bool release_hot=false,release_fault=false,peer_offer=false;
    std::array<GetState,Gets> gs{};
    std::array<MediaState,Medias> ms{};
    std::array<Beat,Medias> data{};
    std::array<Code,Medias> initial{},backing{};
    std::optional<Get> offer,active;
    std::optional<SLC> slc_active;
    std::optional<CacheHead> held;
    std::optional<Head> held_peer;
    std::array<unsigned,lanes> refs{};
    std::array<std::array<std::optional<unsigned>,8>,lanes> rows{};

    void need(bool x,const char* msg) {
        ++checks;
        if(!x)throw std::runtime_error("cycle="+std::to_string(cycle)+" phase="+phase+" "+msg);
    }
    template<class P> void until(P p,const char* msg) {
        for(unsigned i=0;i<1700&&!p();++i)tick();
        need(p(),msg);
    }
    void step(unsigned n){while(n--)tick();}
    bool hold_hot() const {return ms[Hot].cas&&!ms[Hot].phy&&!release_hot;}
    bool hold_fault() const {return ms[Fault].cas&&!ms[Fault].phy&&!release_fault;}
    bool cache_debt() const {return (ms[Hot].record&&!ms[Hot].typed)||(ms[Fault].record&&!ms[Fault].typed);}
    static Media backing_for(Get t) {return t==First?Hot:t==BadMedia?Fault:Medias;}
    static Get slc_get(SLC t) {return t==WarmLookup?Repeat:t==ErrorLookup?BadMedia:First;}
    Beat media_value(Media m) const {return cfg[m].fail?Beat{}:data[m];}
    void seed() {
        Beat anchor{};
        for(unsigned i=0;i<64;++i)anchor[i]=Byte(i);
        const std::array<Byte,8> parity{0xa9,0xdc,0x83,0xc2,0x20,0x87,0x5d,0x8b};
        const auto known=encode(anchor);
        need(std::equal(parity.begin(),parity.end(),known.begin()+64),"independent RS1 parity anchor changed");
        for(unsigned i=0;i<Medias;++i){
            data[i]=pattern(0x74+21*i);initial[i]=encode(data[i]);
            need(data[i]!=Beat{},"zero fixture media could hide terminal/data mismatch");
            for(unsigned j=0;j<i;++j)need(initial[i]!=initial[j],"upper/lower sources were indistinguishable");
        }
        backing=initial;
    }
    void drive_phy() {
        d.phy_cmd_ready=15;d.phy_cpl_valid=d.phy_cpl_write=d.phy_cpl_error=0;
        for(unsigned l=0;l<lanes;++l) {
            d.phy_cpl_token[l]=0;pack(d.phy_cpl_rcode[l],Code{});
            const auto m=lane_owner[l];
            if(m==Medias)continue;
            const auto& q=ms[m];
            if(!q.cas||q.phy||q.due>cycle||(m==Hot&&!release_hot)||(m==Fault&&!release_fault))continue;
            d.phy_cpl_valid|=1u<<l;d.phy_cpl_token[l]=q.phy_token;
            if(cfg[m].fail)d.phy_cpl_error|=1u<<l;
            else pack(d.phy_cpl_rcode[l],q.snapshot);
        }
    }
    void front(Edge& e) {
        need(d.windows_ok&&d.cache_profile_ok&&!d.cache_protocol_fault&&!d.slice_parked&&
             !d.refresh_overdue&&!d.phy_protocol_fault&&!d.guard_protocol_fault&&!d.lane_guard_protocol_fault&&
             !d.router_protocol_fault&&!d.span_protocol_fault&&!d.patrol_protocol_fault,
             "unexpected active hardware diagnostics or unsupported concrete geometry");
        need(d.storage_format==rs_format&&bool(d.media_open)==(formats==1&&!wrong)&&
             bool(d.media_format_fault)==(formats==1&&wrong)&&bool(d.media_format_ready)==!formats&&
             bool(d.format_take)==bool(d.media_format_valid&&d.media_format_ready),
             "format mount is not the observed actual one-shot registered qualification");
        e.format=d.format_take;
        if(e.format)need(!formats&&!d.media_open&&d.media_format==(wrong?0u:rs_format),"wrong first-format edge or enum");
        need(!d.span_busy&&!d.span_take&&!d.span_rsp_valid&&!d.child_run_valid&&!d.scrub_req_valid,
             "test must not create maintenance-owned data work");
        if(!d.media_open) {
            need(!d.get_ready&&!d.peer_req_ready&&!d.cache_rsp_valid&&!d.peer_rsp_valid&&
                 !d.cache_slice_req_fire&&!d.cache_slice_rsp_fire&&!d.cache_fill_req_fire&&!d.cache_fill_rsp_fire&&
                 !d.cache_mem_req_valid&&!d.cache_mem_rsp_valid&&!d.cache_fill_debt&&
                 !d.cache_slc_fill_fire&&!d.cache_slc_lookup_take&&!d.cache_slc_rsp_fire&&
                 !d.cache_slc_bank_write&&!d.cache_slc_bank_read&&!d.cache_dir_update&&
                 !d.fg_req_valid&&!d.fg_rsp_valid&&!d.native_req_valid&&!d.native_rsp_valid,
                 "closed mount created hidden stock, backing, peer, or physical data obligations");
            for(unsigned l=0;l<lanes;++l)need(!d.lane_req_valid[l],"closed router offered a lane request");
            if(d.get_valid)++cold_get_hold;
            if(d.peer_req_valid)++cold_peer_hold;
        }
        if(hold_hot()||hold_fault()) {
            const auto m=hold_hot()?Hot:Fault;
            need(!bit(d.phy_cpl_valid,stripe(cfg[m].addr))&&cache_debt()&&
                 !d.cache_mem_rsp_valid&&!d.cache_slc_fill_fire&&!d.cache_slc_bank_write&&!d.cache_rsp_valid&&
                 !ms[m].native_rsp&&backing[m]==initial[m],"withheld actual PHY READ made unbacked fill, response or store change");
            if(m==Hot)++hot_hold;
        }
        need(bool(d.get_valid)==offer.has_value(),"test withdrew old held GETS before accepted");
        if(offer) {
            const auto t=*offer;const auto& q=get[t];
            need(d.get_txn_id==q.id&&d.get_addr==q.addr&&!gs[t].admitted,"immutable external GETS ID/address changed");
            if(d.get_ready) {
                need(!active&&d.media_open&&!wrong,"new GETS captured before prior slot was paid or while closed");
                e.get_take=t;
            } else if(active==First&&t==Repeat&&held)++repeat_stall;
        }
        if(active)need(!d.get_ready,"stock/local wrapper advertised overwrite of accepted active GETS");
        if(d.cache_slice_req_fire) {
            const auto owner=active?active:e.get_take;
            need(owner&&!get[*owner].local_reject&&!gs[*owner].stock&&(gs[*owner].admitted||e.get_take==owner),
                 "a private original stock request accepted without a legal still-live GETS");
            e.stock_req=true;
        }
        if(held)need(d.cache_rsp_valid,"held original or local typed response withdrew");
        if(d.cache_rsp_valid) {
            need(active&&gs[*active].admitted&&!gs[*active].retired,"cache response lacked original accepted record");
            const auto t=*active;const auto& q=get[t];
            const CacheHead got{d.cache_rsp_id,d.cache_rsp_op,d.cache_rsp_state,d.cache_rsp_sector_mask,
                d.cache_rsp_src,d.cache_rsp_dst,d.cache_rsp_addr,unpack<64>(d.cache_rsp_data),
                bool(d.cache_rsp_local_reject),bool(d.cache_rsp_dirty),bool(d.cache_rsp_ecc_ce),
                bool(d.cache_rsp_ecc_ue),bool(d.cache_rsp_poison)};
            const CacheHead want{q.id,q.op,q.grant,q.sector,src,dst,q.addr,
                (t==First||t==Repeat)?data[Hot]:Beat{},q.local_reject,false,false,false,q.poison};
            need(got==want&&(!held||*held==got),"coherence result changed exact original typed tuple, poison/ECC, or held payload");
            if(q.local_reject)need(!gs[t].stock&&!gs[t].lookup&&!d.cache_slice_rsp_fire,
                                   "locally declined unsupported address consumed original stock response");
            else {
                need(gs[t].stock&&gs[t].lookup_result,"native result skipped true stock request or actual lookup terminal");
                if(t==First)need(ms[Hot].typed&&fill_cmd_results==1&&bank_write_acks==1,
                                 "clean original DATA_E preceded paid real stock fill/banked write");
                if(t==Repeat)need(slc_hits==1&&bank_read_acks==1&&fill_requests==1,
                                  "fresh same-address DATA_S was not from actual frozen stored data");
                if(t==BadMedia)need(ms[Fault].typed&&dir_errors==1&&fill_cmds==1&&bank_writes==1,
                                    "original media error did not poison own directory or bypassed real lower error");
            }
            if(t==First&&!d.cache_rsp_ready)++held_first;
            e.cache_head=got;e.cache_pay=d.cache_rsp_ready;
        }
        e.stock_rsp=d.cache_slice_rsp_fire;
        need(e.stock_rsp==(e.cache_pay&&active&&!get[*active].local_reject),
             "stock result handshake was not the original outward typed response");
    }
    void external_records(Edge& e) {
        const bool req=bool(d.cache_mem_req_valid&&d.cache_mem_req_ready);
        const bool rsp=bool(d.cache_mem_rsp_valid&&d.cache_mem_rsp_ready);
        need(bool(d.cache_fill_req_fire)==req&&bool(d.cache_fill_rsp_fire)==rsp&&
             bool(d.cache_fill_debt)==cache_debt(),"typed adapter request/response no longer reflected real dedicated slot0 debt");
        if(d.cache_mem_req_valid) {
            need(active&&gs[*active].stock&&gs[*active].lookup_result&&backing_for(*active)!=Medias,
                 "actual slot0 request was not issued by a paid original qualifying stock miss");
            const auto m=backing_for(*active);const auto& q=cfg[m];
            need(!ms[m].record&&!cache_debt()&&d.cache_mem_req_id==q.id&&d.cache_mem_req_addr==q.addr&&
                 !d.cache_mem_req_write&&!d.cache_mem_req_poison&&d.cache_mem_req_partition==cache_part&&
                 !d.cache_mem_req_wstrb&&unpack<64>(d.cache_mem_req_wdata)==Beat{},
                 "original backing read lost full shape/identity/window or tried to route writeback");
            if(req)e.cache_mem_take=m;
        }
        if(d.cache_mem_rsp_valid) {
            need(active&&backing_for(*active)!=Medias,"typed P97 result had no actual qualified stock miss");
            const auto m=backing_for(*active);const auto& q=cfg[m];const auto& v=ms[m];
            need(v.record&&v.fg_rsp&&v.phy&&v.native_rsp&&!v.typed&&d.cache_mem_rsp_id==q.id&&
                 d.cache_mem_rsp_addr==q.addr&&bool(d.cache_mem_rsp_error)==q.fail&&
                 bool(d.cache_mem_rsp_poison)==q.fail&&unpack<64>(d.cache_mem_rsp_data)==media_value(m),
                 "actual P97 record response lost full ID/address, independently expected contents/poison or physical provenance");
            if(rsp)e.cache_mem_return=m;
        }
        need(bool(d.peer_req_valid)==peer_offer,"test withdrew the actual independent peer record");
        if(peer_offer) {
            need(d.peer_req_id==equal_id&&d.peer_req_addr==p&&!d.peer_req_write&&!d.peer_req_poison&&
                 d.peer_req_partition==peer_part&&!d.peer_req_strobe&&unpack<64>(d.peer_req_data)==Beat{},
                 "trusted independent typed peer changed under real backpressure");
            if(d.peer_req_ready) {
                need(d.media_open&&hold_hot()&&!ms[Peer].record,"peer did not enter independent slot while old matched READ owed");
                e.peer_take=true;
            }
        }
        if(held_peer)need(d.peer_rsp_valid,"real older-owed independent typed peer receipt withdrew");
        if(d.peer_rsp_valid) {
            const auto& q=ms[Peer];
            const Head got{d.peer_rsp_id,d.peer_rsp_addr,unpack<64>(d.peer_rsp_data),
                           bool(d.peer_rsp_error),bool(d.peer_rsp_poison)};
            need(hold_hot()&&q.record&&q.fg_rsp&&q.native_rsp&&q.phy&&!q.typed&&
                 got==Head{equal_id,p,data[Peer],false,false}&&(!held_peer||*held_peer==got),
                 "same numeric peer ID was not a distinct complete real physical result while A still owed");
            e.peer_head=got;e.peer_pay=d.peer_rsp_ready;
            if(e.peer_pay)++peer_early;else ++peer_hold;
        }
    }

    std::optional<Media> fg_owner(unsigned c) const {
        if(c==1&&ms[Peer].record&&!ms[Peer].typed)return Peer;
        if(c==0&&active) {
            const auto m=backing_for(*active);
            if(m!=Medias&&ms[m].record&&!ms[m].typed)return m;
        }
        return std::nullopt;
    }
    void fabric(Edge& e) {
        for(unsigned c=0;c<2;++c) {
            if(bit(d.fg_req_valid,c)) {
                const auto owned=fg_owner(c);
                need(owned.has_value(),"foreground read offer lacked exact typed accepted record");
                const auto m=*owned;const auto& q=cfg[m];
                need(!ms[m].escrow&&!bit(d.fg_req_write,c)&&d.fg_req_tag[c]==q.id&&
                     d.fg_req_beat[c]==q.addr/64&&!d.fg_req_strobe[c]&&unpack<64>(d.fg_req_data[c])==Beat{},
                     "typed record lost its dedicated ring client, exact 26-bit guard beat or zero read writes");
                e.escrow[m]=bit(d.fg_req_ready,c);
            }
            if(bit(d.fg_rsp_valid,c)) {
                const auto owned=fg_owner(c);
                need(owned.has_value(),"foreground returned to an unowned exact typed client");
                const auto m=*owned;const auto& q=cfg[m];const auto& st=ms[m];
                need(st.guard&&st.native_rsp&&st.phy&&!st.fg_rsp&&!bit(d.fg_rsp_write,c)&&
                     d.fg_rsp_tag[c]==q.id&&!bit(d.fg_rsp_corrected,c)&&bit(d.fg_rsp_error,c)==q.fail&&
                     unpack<64>(d.fg_rsp_data[c])==media_value(m),
                     "actual foreground native payment/typed status/data or opaque ID was not preserved");
                e.fg_pay[m]=bit(d.fg_rsp_ready,c);
            }
        }
        for(unsigned l=0;l<lanes;++l) {
            const unsigned v=d.lane_req_valid[l], takes=v&d.lane_req_ready[l];
            need(!(v&~3u)&&!(takes&(takes-1)),"foreign client or multiple grants on actual guarded lane");
            for(unsigned c=0;c<2;++c)if(bit(v,c)) {
                const auto owned=fg_owner(c);
                need(owned.has_value(),"actual router guard input without owned prior typed client");
                const auto m=*owned;const auto& q=cfg[m];const auto& st=ms[m];
                need(st.escrow&&st.escrow_at<cycle&&!st.guard&&stripe(q.addr)==l&&
                     d.lane_req_local[l][c]==local(q.addr)&&d.lane_req_op[l][c]==read&&d.lane_req_tag[l][c]==q.id,
                     "lane guard lost full-width router escrow, stripe address, read or original equal ID");
                e.guard[m]=bit(takes,c);
            }
            const auto m=lane_owner[l];
            if(bit(d.native_req_valid,l)) {
                need(m!=Medias,"unowned non-data stripe got a native request");
                const auto& st=ms[m];
                need(st.guard&&!st.native&&d.native_req_beat[l]==local(cfg[m].addr)&&
                     !bit(d.native_req_write,l)&&unpack<64>(d.native_req_data[l])==Beat{}&&
                     (m!=Peer||hold_hot()),"native read did not follow actual owned guard or older A's physical debt");
                if(bit(d.native_req_ready,l))e.native_take[m]=unsigned(d.native_req_tag[l]);
            }
            if(bit(d.native_rsp_valid,l)) {
                need(m!=Medias,"unowned non-data stripe got a native response");
                const auto& st=ms[m];const auto& q=cfg[m];
                need(st.native&&st.cas&&st.phy&&!st.native_rsp&&d.native_rsp_tag[l]==st.native_tag&&
                     !bit(d.native_rsp_write,l)&&!bit(d.native_rsp_corrected,l)&&bit(d.native_rsp_error,l)==q.fail&&
                     unpack<64>(d.native_rsp_data[l])==media_value(m),
                     "actual native return lacked matching genuine physical pay, direction, status or independent bytes");
                e.native_pay[m]=bit(d.native_rsp_ready,l);
            }
        }
    }
    void phy(Edge& e) {
        for(unsigned l=0;l<lanes;++l) {
            const auto m=lane_owner[l];
            if(bit(d.phy_cmd_valid&d.phy_cmd_ready,l)) {
                const unsigned op=d.phy_cmd_op[l],bank=d.phy_cmd_bank[l],row=d.phy_cmd_row[l],col=d.phy_cmd_col[l];
                const unsigned token=d.phy_cmd_token[l];
                need(bank<8&&op<=Ref&&unpack<72>(d.phy_cmd_wcode[l])==Code{},"unexpected command, physical WR or write operand");
                const auto open=rows[l][bank];
                if(op==Rd||op==Wr) {
                    need(op==Rd&&m!=Medias&&d.media_open&&ms[m].native&&!ms[m].cas&&open&&*open==row,
                         "true physical data command lacked uniquely booked read or legal open row");
                    const Addr physical=((Addr(row)*8+bank)*64+col)*256+64*l;
                    need(physical==cfg[m].addr&&backing[m]==initial[m]&&(m!=Peer||hold_hot()),
                         "allowed high half/lower peer normalized to wrong row, lane or original media");
                    e.cas[l]=Cas{m,token,backing[m]};
                } else {
                    need(!token,"maintenance command gained a physical data token");
                    if(op==Act){need(!open,"ACT with active old row");e.act_bank[l]=bank;e.act_row[l]=row;}
                    else if(op==Pre){need(open.has_value(),"PRE without outstanding active row");e.pre_bank[l]=bank;}
                    else {need(!open,"REF with active row");e.ref[l]=true;}
                }
            }
            if(bit(d.phy_cpl_valid,l)) {
                need(m!=Medias&&bit(d.phy_cpl_ready,l),"actual matched PHY completion was refused or had no live lane");
                const auto& st=ms[m];const auto& q=cfg[m];
                need(st.cas&&!st.phy&&st.due<=cycle&&d.phy_cpl_token[l]==st.phy_token&&
                     !bit(d.phy_cpl_write,l)&&bit(d.phy_cpl_error,l)==q.fail&&
                     unpack<72>(d.phy_cpl_rcode[l])==(q.fail?Code{}:st.snapshot)&&(m!=Peer||hold_hot()),
                     "completion did not pay its actual old full token/lane/direction and real stored word");
                e.phy_pay[m]=true;
            }
        }
    }
    void slc(Edge& e) {
        if(d.cache_slc_lookup_take) {
            need(active&&gs[*active].stock&&!gs[*active].lookup&&!slc_active&&!get[*active].local_reject,
                 "frozen lookup took work before original stock GETS or after local rejection");
            e.slc_take=*active==First?ColdLookup:*active==Repeat?WarmLookup:ErrorLookup;
        }
        if(d.cache_slc_fill_fire) {
            need(active==First&&gs[First].lookup_result&&ms[Hot].typed&&!slc_active&&!e.slc_take&&!fill_cmds&&
                 d.cache_slc_fill_addr==a&&unpack<64>(d.cache_slc_fill_data)==data[Hot],
                 "original stock fill did not use genuine paid A 64-byte result or did not skip failed refill");
            e.slc_take=Fill;e.fill_cmd=true;
        }
        if(d.cache_slc_bank_write) {
            need(slc_active==Fill&&fill_cmds==1&&!bank_writes&&ms[Hot].typed&&ms[Hot].phy,
                 "actual non-scrub bank wrote without original successful coherent fill");
            e.bank_write=true;
        }
        if(d.cache_slc_bank_write_ack) {
            need(slc_active==Fill&&bank_writes==1&&!bank_write_acks,
                 "actual non-scrub bank acknowledgment preceded matching real full write");
            e.bank_write_ack=true;
        }
        if(d.cache_slc_bank_read) {
            need(slc_active==WarmLookup&&!bank_reads&&bank_write_acks==1,
                 "unexpected direct stock RAM read or repeat was not from an actual filled bank");
            e.bank_read=true;
        }
        if(d.cache_slc_bank_read_ack) {
            need(slc_active==WarmLookup&&bank_reads==1&&!bank_read_acks,
                 "stock RAM read acknowledgment preceded actual repeat lookup data request");
            e.bank_read_ack=true;
        }
        if(d.cache_slc_rsp_fire) {
            need(slc_active&&active==slc_get(*slc_active),"true SLC return lacked its prior command and owner");
            const auto q=*slc_active;const auto t=slc_get(q);
            const bool with_data=q==Fill||q==WarmLookup;
            need(d.cache_slc_rsp_id==get[t].id&&bool(d.cache_slc_rsp_hit)==(q==WarmLookup)&&
                 unpack<64>(d.cache_slc_rsp_data)==(with_data?data[Hot]:Beat{})&&
                 (q!=Fill||bank_write_acks==1)&&(q!=WarmLookup||bank_read_acks==1),
                 "real SLC miss, fill/return or same-address RAM hit data did not match exact intent");
            e.slc_rsp=true;
        }
        if(d.cache_dir_update) {
            need(active&&gs[*active].stock&&!get[*active].local_reject&&d.cache_dir_addr==get[*active].addr,
                 "unowned stock directory updated foreign or locally rejected address");
            if(d.cache_dir_state==dir_poison) {
                need(active==BadMedia&&ms[Fault].typed&&ms[Fault].phy&&!dir_errors,
                     "old dirty or malformed request masqueraded as actual qualified B poison");
                e.dir_error=true;
            }
        }
    }

    void commit(const Edge& e) {
        if(e.format){++formats;d.media_format_valid=0;}
        if(e.get_take) {
            const auto t=*e.get_take;
            active=t;gs[t].admitted=true;offer.reset();d.get_valid=0;++host_takes;
        }
        if(e.stock_req){gs[*active].stock=true;++stock_takes;}
        if(e.stock_rsp)++stock_results;
        if(e.cache_head&&!e.cache_pay)held=e.cache_head;
        if(e.cache_pay) {
            if(get[*active].local_reject)++local_rejects;
            gs[*active].retired=true;active.reset();held.reset();++host_results;
        }
        if(e.peer_take){peer_offer=false;d.peer_req_valid=0;ms[Peer].record=true;++peer_takes;}
        if(e.peer_head&&!e.peer_pay)held_peer=e.peer_head;
        if(e.peer_pay){held_peer.reset();ms[Peer].typed=true;++peer_results;}
        if(e.cache_mem_take){ms[*e.cache_mem_take].record=true;++fill_requests;}
        if(e.cache_mem_return){ms[*e.cache_mem_return].typed=true;++fill_results;}
        if(e.slc_take) {
            slc_active=e.slc_take;
            if(e.fill_cmd)++fill_cmds;
            else gs[slc_get(*e.slc_take)].lookup=true;
        }
        if(e.slc_rsp) {
            const auto k=*slc_active;
            if(k==Fill)++fill_cmd_results;
            else {
                gs[slc_get(k)].lookup_result=true;
                if(k==WarmLookup)++slc_hits;else ++slc_misses;
            }
            slc_active.reset();
        }
        if(e.bank_write)++bank_writes;
        if(e.bank_write_ack)++bank_write_acks;
        if(e.bank_read)++bank_reads;
        if(e.bank_read_ack)++bank_read_acks;
        if(e.dir_error)++dir_errors;
        for(unsigned i=0;i<Medias;++i) {
            auto& q=ms[i];
            if(e.escrow[i]){q.escrow=true;q.escrow_at=cycle;++fg_takes;}
            if(e.guard[i]){q.guard=true;++guard_takes;}
            if(e.native_take[i]){q.native=true;q.native_tag=*e.native_take[i];}
            if(e.phy_pay[i]){q.phy=true;++phy_pays;if(cfg[i].fail)++phy_errors;}
            if(e.native_pay[i]){q.native_rsp=true;++native_results;}
            if(e.fg_pay[i]){q.fg_rsp=true;++fg_results;}
        }
        for(unsigned l=0;l<lanes;++l) {
            if(e.act_bank[l])rows[l][*e.act_bank[l]]=e.act_row[l];
            if(e.pre_bank[l])rows[l][*e.pre_bank[l]].reset();
            if(e.cas[l]){
                const auto& op=*e.cas[l];auto& q=ms[op.media];
                q.cas=true;q.phy_token=op.token;q.due=cycle+4;q.snapshot=op.snapshot;++phy_reads;
            }
            if(e.ref[l]&&wrong&&formats&&!e.format)++refs[l];
        }
    }
    void tick() {
        need(cycle<5100,"bounded actual private clean-fill witness exhausted");
        d.clk=0;drive_phy();d.eval();
        Edge e;
        if(!d.reset){front(e);external_records(e);fabric(e);phy(e);slc(e);}
        d.clk=1;d.eval();
        if(!d.reset)commit(e);
        ++cycle;
        d.clk=0;drive_phy();d.eval();
    }
    void reset() {
        d.clk=0;d.reset=1;
        d.get_valid=d.get_txn_id=d.get_addr=d.cache_rsp_ready=0;
        d.peer_req_valid=d.peer_req_write=d.peer_req_poison=d.peer_rsp_ready=0;
        d.peer_req_id=d.peer_req_addr=d.peer_req_strobe=d.peer_req_partition=0;
        pack(d.peer_req_data,Beat{});
        d.media_format_valid=d.media_format=d.foreground_busy_hint=d.span_run_valid=d.span_rsp_ready=0;
        d.span_run_tag=d.span_run_start_addr=d.span_run_end_addr=0;
        d.span_run_max_attempts=d.span_run_max_lane_cycles=d.span_run_gap_cycles=0;
        seed();step(6);d.reset=0;tick();
    }
    void submit(Get t) {
        need(!offer&&!d.get_valid&&!gs[t].admitted,"test tried to replace a live immutable GETS");
        offer=t;d.get_valid=1;d.get_txn_id=get[t].id;d.get_addr=get[t].addr;
    }
    void submit_peer() {
        need(!peer_offer&&!ms[Peer].record,"test tried to replace peer's live record");
        peer_offer=true;d.peer_req_valid=1;d.peer_req_write=0;d.peer_req_poison=0;
        d.peer_req_id=equal_id;d.peer_req_addr=p;d.peer_req_strobe=0;d.peer_req_partition=peer_part;
        pack(d.peer_req_data,Beat{});
    }
    void take(Get t,unsigned stall=0) {
        until([&]{return active==t&&held.has_value();},"exact original or local GETS result never became valid");
        step(stall);d.cache_rsp_ready=1;tick();d.cache_rsp_ready=0;
        need(gs[t].retired&&!active&&!held,"actual full held addressed GETS result was not taken");
    }
    void one_local(Get t) {
        need(get[t].local_reject,"nonlocal proof case was called a local rejection");
        submit(t);take(t,4);
    }

    void mounted() {
        phase="pre-mounted genuine GETS then registered legal media; real upper lower-sector native READ";
        submit(First);step(6);
        d.media_format=rs_format;d.media_format_valid=1;
        until([&]{return hold_hot();},"actual old A physical RD token never became owed");
        need(cold_get_hold>=6&&formats==1&&stock_takes==1&&fill_requests==1&&
             gs[First].lookup_result&&!fill_cmds&&ms[Hot].guard&&!ms[Hot].typed&&phy_reads==1,
             "A was not a distinct genuine stock cache miss with an already accepted native RD");

        phase="real low slot1 opposite stripe, same opaque ID, held and paid before actual old A";
        submit_peer();
        until([&]{return held_peer.has_value();},"independent actual typed slot1 cached no real physically sourced result");
        step(7);d.peer_rsp_ready=1;tick();d.peer_rsp_ready=0;
        need(peer_early==1&&peer_hold>=8&&hold_hot()&&ms[Peer].typed&&!ms[Hot].typed&&!fill_cmds,
             "low same-ID peer did not physically pay independently of older unsupplied A");

        phase="actual A payment, one stock fill and genuine held original DATA_E";
        release_hot=true;
        until([&]{return active==First&&held.has_value();},"actual successful stock original DATA_E was never held");
        need(fill_cmds==1&&fill_cmd_results==1&&bank_writes==1&&bank_write_acks==1&&
             phy_reads==2&&ms[Hot].typed&&ms[Peer].typed&&!bank_reads,
             "successful fetch did not physically commit exactly one clean stock cache fill");
        submit(Repeat);step(8);
        need(held&&active==First&&offer==Repeat&&!gs[Repeat].admitted&&repeat_stall>=8,
             "distinct fresh GETS overwrote old stable original response");
        take(First);
        need(offer==Repeat&&!gs[Repeat].admitted,"new same-cache hit entered on old final response edge");

        phase="new-ID genuine original SLC bank hit, no backing refill, exact DATA_S";
        take(Repeat,5);
        need(fill_requests==1&&fill_results==1&&fill_cmds==1&&bank_write_acks==1&&
             bank_reads==1&&bank_read_acks==1&&slc_hits==1&&phy_reads==2,
             "same-address stock cache hit again consumed external memory or skipped actual bank data");

        phase="distinct physical B exact matching link error, genuine fused poisoned original coherence result";
        submit(BadMedia);
        until([&]{return hold_fault();},"independent B true original miss did not book physical RD");
        step(7);release_fault=true;
        take(BadMedia,6);
        need(ms[Fault].typed&&dir_errors==1&&phy_errors==1&&fill_cmds==1&&bank_writes==1&&backing==initial,
             "failed matched physical B was fabricated, retried/written into cache or corrupted backing");

        phase="exact local upper-sector, misaligned, high-alias GETS refusals after real failure";
        one_local(Upper);one_local(Misaligned);one_local(HighAlias);step(8);
        need(host_takes==6&&host_results==6&&stock_takes==3&&stock_results==3&&
             fill_requests==2&&fill_results==2&&peer_takes==1&&peer_results==1&&
             fg_takes==3&&fg_results==3&&guard_takes==3&&phy_reads==3&&phy_pays==3&&
             native_results==3&&phy_errors==1&&fill_cmds==1&&bank_writes==1&&bank_write_acks==1&&
             bank_reads==1&&bank_read_acks==1&&slc_hits==1&&slc_misses==2&&dir_errors==1&&
             local_rejects==3&&hot_hold>=8&&held_first>=8&&repeat_stall>=8&&backing==initial&&
             !offer&&!active&&!held&&!held_peer&&!slc_active&&!d.cache_rsp_valid&&!d.peer_rsp_valid,
             "final original/typed on-wire ownership, SLC storage and physical no-rewrite accounting changed");
        for(unsigned i=0;i<Gets;++i){
            const auto& q=gs[i];
            need(q.admitted&&q.retired&&q.stock==!get[i].local_reject&&q.lookup==q.stock&&q.lookup_result==q.stock,
                 "local and real stock caller debt accounting mixed independently documented scopes");
        }
        for(const auto& q:ms)need(q.record&&q.escrow&&q.guard&&q.native&&q.cas&&q.phy&&q.native_rsp&&q.fg_rsp&&q.typed,
                                "exact physical/guard/typed evidence omitted an actually owed edge");
        std::cout<<"PASS l2_p2_guarded_clean_fill_mounted checks="<<checks<<" cycles="<<cycle
                 <<" get_takes="<<host_takes<<" get_receipts="<<host_results
                 <<" stock_takes="<<stock_takes<<" stock_receipts="<<stock_results
                 <<" slot0_reads="<<fill_requests<<" slot0_receipts="<<fill_results
                 <<" peer_takes="<<peer_takes<<" peer_receipts="<<peer_results<<" peer_paid_old_owed="<<peer_early
                 <<" old_phy_hold="<<hot_hold<<" peer_hold="<<peer_hold<<" data_e_hold="<<held_first
                 <<" queued_repeat_hold="<<repeat_stall<<" slc_fill_cmds="<<fill_cmds
                 <<" slc_bank_writes="<<bank_writes<<" slc_bank_write_acks="<<bank_write_acks
                 <<" slc_hits="<<slc_hits<<" slc_misses="<<slc_misses<<" slc_bank_reads="<<bank_reads
                 <<" slc_bank_read_acks="<<bank_read_acks<<" poisoned_dir_updates="<<dir_errors<<" local_rejects="<<local_rejects
                 <<" lane_admits="<<guard_takes<<" phy_reads="<<phy_reads<<" phy_writes=0"
                 <<" phy_errors="<<phy_errors<<" native_returns="<<native_results<<'\n';
    }
    void wrong_first() {
        phase="wrong registered first declaration; genuine immutable GETS and typed low peer held";
        submit(First);submit_peer();
        d.cache_rsp_ready=1;d.peer_rsp_ready=1;step(7);
        d.media_format=0;d.media_format_valid=1;
        until([&]{return d.media_format_fault;},"wrong trusted first format was not accepted and latched");
        d.media_format=rs_format;d.media_format_valid=1;
        until([&]{return refs[0]&&refs[1]&&refs[2]&&refs[3];},"closed data mount did not permit four genuine REF lanes");
        step(8);
        need(d.media_format_valid&&d.media_format==rs_format&&!d.media_format_ready&&d.media_format_fault&&
             !d.media_open&&formats==1&&d.get_valid&&d.peer_req_valid&&offer==First&&peer_offer&&
             cold_get_hold>=16&&cold_peer_hold==cold_get_hold&&!host_takes&&!host_results&&!stock_takes&&
             !stock_results&&!peer_takes&&!peer_results&&!fill_requests&&!fill_results&&!bank_writes&&
             !guard_takes&&!phy_reads&&!phy_pays&&!native_results&&backing==initial,
             "wrong initial format reopened or silently spent authentic held logical/data debt");
        std::cout<<"PASS l2_p2_guarded_clean_fill_wrong_first checks="<<checks<<" cycles="<<cycle
                 <<" format_accepts="<<formats<<" held_get="<<cold_get_hold<<" held_peer="<<cold_peer_hold
                 <<" get_takes=0 get_receipts=0 slot0_reads=0 slot0_receipts=0 peer_takes=0 peer_receipts=0"
                 <<" phy_reads=0 phy_writes=0 native_returns=0"
                 <<" ref0="<<refs[0]<<" ref1="<<refs[1]<<" ref2="<<refs[2]<<" ref3="<<refs[3]<<'\n';
        // Test ends with authentic, denied offers intact.
    }
public:
    explicit Bench(bool wrong_first):wrong(wrong_first){}
    void run(){reset();if(wrong)wrong_first();else mounted();d.final();}
};
} // namespace

int main(int argc,char** argv) {
    const bool wrong=argc==2&&std::string(argv[1])=="--wrong-first";
    if(argc!=1&&!wrong){std::cerr<<"unknown P98 fixture mode\n";return 2;}
    Verilated::commandArgs(argc,argv);
    try{Bench b(wrong);b.run();return 0;}
    catch(const std::exception& e){std::cerr<<"FAIL l2_p2_guarded_clean_fill "<<e.what()<<'\n';return 1;}
}

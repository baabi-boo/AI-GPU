// SPDX-License-Identifier: Apache-2.0
// The flattened board drives typed slice records and modeled RS1 media only.
// Its observer wires do not inject a guard response or a patrol completion.
#include "Vtb_hbm3e_banked_guarded_rs_p2_backing_top.h"
#include "verilated.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Wide = std::uint64_t;
using Beat = std::array<Byte,64>;
using Code = std::array<Byte,72>;

constexpr unsigned slices=2, lanes=4, rs_format=1;
constexpr unsigned read=0, write=1, scrub=2, high_lane=3, patrol_client=slices+high_lane;
constexpr unsigned span_tag=0x6b, span_cycles=1200, span_gap=2, span_mask=1u<<high_lane;
constexpr Wide last=0xffffffc0ULL, end=0x100000000ULL, alias=0x1ffffffc0ULL;
constexpr Wide low=0x2040, transport=0x2080, uncorrectable=0xffffff80ULL;
constexpr unsigned low_part=1, high_part=6, same_id=0xa6;
constexpr Wide patch_mask=0x8500020001200409ULL;
constexpr bool bit(Wide value,unsigned i) {return (value>>i)&1u;}
constexpr unsigned stripe(Wide a) {return unsigned((a>>6)&3u);}
constexpr unsigned local(Wide a) {return unsigned(a>>8);}
static_assert(last+64==end && stripe(last)==3 && local(last)==0xffffff);
static_assert((alias & 0xffffffffULL)==last && alias!=last);
static_assert(stripe(low)==1 && stripe(transport)==2 && stripe(uncorrectable)==2);
static_assert(patch_mask && ~patch_mask && bit(patch_mask,0) && bit(patch_mask,63) && !bit(patch_mask,62));

enum Image : unsigned {High, Low, Uncorrectable, Transport, Images};
constexpr std::array<Wide,Images> address{last,low,uncorrectable,transport};
enum Result : unsigned {Okay, LocalReject, RsError, LinkError};
enum Tx : unsigned {
    Patch, Young, ZeroMask, AliasWrite, Unaligned, WrongPartition, Poisoned,
    WrongWindow, UeRead, LinkRead, HighReadback, LowReadback, TxCount
};
struct Request {
    unsigned slice;
    Wide addr;
    unsigned id,part;
    bool wr,poison;
    Wide strobes;
    Result outcome;
};
constexpr std::array<Request,TxCount> request{{
    {1,last,same_id,high_part,true,false,patch_mask,Okay},
    {0,low,same_id,low_part,false,false,0,Okay},
    {0,low,0x31,low_part,true,false,0,Okay},
    {1,alias,0x42,high_part,true,false,~Wide(0),LocalReject},
    {1,last+8,0x43,high_part,true,false,patch_mask,LocalReject},
    {1,last,0x44,low_part,true,false,patch_mask,LocalReject},
    {1,last,0x45,high_part,true,true,patch_mask,LocalReject},
    {1,low,0x46,high_part,true,false,patch_mask,LocalReject},
    {1,uncorrectable,0x92,high_part,false,false,0,RsError},
    {0,transport,0x93,low_part,false,false,0,LinkError},
    {1,last,0x94,high_part,false,false,0,Okay},
    {0,low,0x95,low_part,false,false,0,Okay},
}};

enum Event : unsigned {
    ScanRead, RepairWrite, PeerRead, RmwRead, RmwWrite,
    MediaUe, MediaLink, FinalHigh, FinalLow, Events
};
struct Operation {Image image; Tx owner; bool wr; bool corrected; bool error;};
constexpr std::array<Operation,Events> operation{{
    {High,TxCount,false,true,false},{High,TxCount,true,false,false},
    {Low,Young,false,false,false},{High,Patch,false,false,false},
    {High,Patch,true,false,false},{Uncorrectable,UeRead,false,false,true},
    {Transport,LinkRead,false,false,true},{High,HighReadback,false,false,false},
    {Low,LowReadback,false,false,false},
}};
constexpr std::array<std::array<Event,5>,lanes> order{{
    {Events,Events,Events,Events,Events},
    {PeerRead,FinalLow,Events,Events,Events},
    {MediaUe,MediaLink,Events,Events,Events},
    {ScanRead,RepairWrite,RmwRead,RmwWrite,FinalHigh},
}};
constexpr std::array<unsigned,lanes> order_count{0,2,2,5};
enum Command : unsigned {Act, Pre, Rd, Wr, Ref};

template <std::size_t N,class T> std::array<Byte,N> unpack(const T& p) {
    std::array<Byte,N> a{};
    for(unsigned i=0;i<N;++i) a[i]=Byte(p[i/4]>>(8*(i%4)));
    return a;
}
template <class T,std::size_t N> void pack(T& p,const std::array<Byte,N>& a) {
    static_assert(N%4==0);
    for(unsigned w=0;w<N/4;++w) {
        std::uint32_t value=0;
        for(unsigned b=0;b<4;++b) value|=std::uint32_t(a[4*w+b])<<(8*b);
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

struct Receipt {
    unsigned id=0;
    Wide addr=0;
    Beat data{};
    bool error=false,poison=false;
    bool operator==(const Receipt&) const=default;
};
struct Lower {
    bool wr=false;
    unsigned beat=0,tag=0;
    Beat data{};
    Wide strobes=0;
    bool operator==(const Lower&) const=default;
};
struct RawLane {
    unsigned status=0,next=0,attempted=0,clean=0,repaired=0;
    bool failed=false;
    unsigned fail_addr=0,port=0,elapsed=0;
    bool operator==(const RawLane&) const=default;
};
struct SpanReceipt {
    unsigned tag=0,status=0;
    Wide start=0,end=0,plan_end=0;
    unsigned target=0,launch=0,received=0,attempted=0,clean=0,repaired=0;
    std::array<RawLane,lanes> lane{};
    bool operator==(const SpanReceipt&) const=default;
};
struct Ticket {
    bool admitted=false,escrow=false,guard=false,returned=false,retired=false;
    unsigned accepted_at=0,escrow_at=0,guard_at=0;
};
struct SpanState {
    bool offered=false,active=false,launched=false,scrub_admitted=false,scrub_paid=false,retired=false;
    std::optional<unsigned> escrow_tag;
    unsigned escrow_at=0;
    std::optional<RawLane> child;
    std::optional<SpanReceipt> held;
};
struct Flight {
    Event event=Events;
    unsigned native_tag=0;
    std::optional<unsigned> token;
    unsigned due=0;
    bool paid=false;
    Code snapshot{};
};
struct Cas {
    unsigned token=0;
    Code code{};
};

// Validate all signals against the same pre-edge ownership snapshot. Commit
// testbench ledgers only after the model executes the actual clock edge.
struct Edge {
    bool format=false,span=false,child_run=false,scrub_lower=false,scrub_guard=false,scrub_rsp=false,span_rsp=false;
    unsigned scrub_tag=0;
    std::optional<RawLane> child_rsp;
    std::optional<SpanReceipt> span_head;
    std::array<std::optional<Tx>,slices> intake{},fg_take{},guard_take{},fg_return{},retire{};
    std::array<std::optional<Receipt>,slices> result{};
    std::array<std::optional<Lower>,slices> fg_offer{};
    std::array<std::optional<Flight>,lanes> native_take{};
    std::array<std::optional<Cas>,lanes> cas{};
    std::array<std::optional<Event>,lanes> ack{},native_return{};
    std::array<std::optional<unsigned>,lanes> act_bank{},act_row{},pre_bank{};
    std::array<bool,lanes> refresh{};
};

class Bench {
    Vtb_hbm3e_banked_guarded_rs_p2_backing_top d;
    const bool wrong;
    bool release_repair=false,release_patch=false;
    const char* phase="reset";
    unsigned cycle=0,checks=0,format_takes=0;
    unsigned fg_takes=0,fg_returns=0,guard_takes=0,logical_noops=0,local_rejects=0;
    unsigned reads=0,writes=0,phy_acks=0,phy_errors=0,native_returns=0,native_errors=0;
    unsigned repair_block=0,patch_block=0,young_hold=0,queued_block=0,early_peer=0,equal_intake=0;
    unsigned span_takes=0,child_runs=0,child_returns=0,scrub_returns=0,span_results=0,span_hold=0;
    unsigned cold_records=0,cold_span=0;
    std::array<unsigned,slices> req_count{},rsp_count{};
    std::array<unsigned,lanes> cursor{},ref_count{};
    std::array<Beat,Images> value{};
    std::array<Code,Images> clean{},initial{},backing{};
    Beat patch{},merged{},zero_data{};
    Code merged_code{};
    std::array<std::optional<Tx>,slices> offered{},active{};
    std::array<std::optional<Receipt>,slices> held{};
    std::array<std::optional<Lower>,slices> held_fg{};
    std::array<Ticket,TxCount> state{};
    std::array<bool,Events> accepted{},cas_seen{},paid{},returned{};
    std::array<std::optional<Flight>,lanes> flight{};
    std::array<std::array<std::optional<unsigned>,8>,lanes> rows{};
    SpanState span;

    void need(bool ok,const char* msg) {
        ++checks;
        if(!ok)throw std::runtime_error("cycle="+std::to_string(cycle)+" phase="+phase+" "+msg);
    }
    template<class P> void until(P predicate,const char* msg) {
        for(unsigned k=0;k<1700&&!predicate();++k)tick();
        need(predicate(),msg);
    }
    void step(unsigned n){while(n--)tick();}
    Wide span_end() const {return end+(wrong?64u:0u);}
    bool repair_owed() const {return outstanding(RepairWrite)&&!release_repair;}
    bool patch_owed() const {return outstanding(RmwWrite)&&!release_patch;}
    bool outstanding(Event e) const {
        const auto& f=flight[stripe(address[operation[e].image])];
        return f&&f->event==e&&f->token&&!f->paid;
    }
    void seed() {
        Beat anchor{};
        for(unsigned i=0;i<64;++i)anchor[i]=Byte(i);
        const std::array<Byte,8> parity{0xa9,0xdc,0x83,0xc2,0x20,0x87,0x5d,0x8b};
        const auto proof=encode(anchor);
        need(std::equal(parity.begin(),parity.end(),proof.begin()+64),"independent RS1 parity anchor changed");
        for(unsigned i=0;i<Images;++i) {
            value[i]=pattern(0x51+17*i);clean[i]=encode(value[i]);initial[i]=clean[i];
            for(unsigned j=0;j<i;++j)need(clean[i]!=clean[j]&&address[i]!=address[j],"fixture images alias");
        }
        // P82's known bounded cases: opposite interleaves are repairable;
        // its characterized two even-byte corruption is uncorrectable.
        initial[High][0]^=0xa1;
        initial[High][1]^=0x13;
        initial[Uncorrectable][0]^=4;
        initial[Uncorrectable][10]^=1;
        backing=initial;
        for(unsigned i=0;i<64;++i){
            patch[i]=value[High][i]^Byte(1+(29*i+11)%255);
            zero_data[i]=value[Low][i]^0xff;
            merged[i]=bit(patch_mask,i)?patch[i]:value[High][i];
            need(patch[i]!=value[High][i]&&zero_data[i]!=value[Low][i]&&
                 ((merged[i]!=value[High][i])==bit(patch_mask,i)),"weak byte preservation oracle");
        }
        merged_code=encode(merged);
        need(merged_code!=clean[High]&&initial[High]!=clean[High]&&
             initial[Uncorrectable]!=clean[Uncorrectable],"weak physical repair/error sentinels");
    }
    Beat operand(Tx t) const {return t==ZeroMask?zero_data:patch;}
    Beat expected_data(Tx t) const {
        if(t==Young||t==LowReadback)return value[Low];
        if(t==HighReadback)return merged;
        return {};
    }
    Beat expected_native_read(Event e) const {
        if(operation[e].error||operation[e].wr)return {};
        return e==FinalHigh?merged:value[operation[e].image];
    }
    Code expected_old_code(Event e) const {
        const auto im=operation[e].image;
        if(e==ScanRead||e==RepairWrite||e==MediaUe)return initial[im];
        if(e==FinalHigh)return merged_code;
        return clean[im];
    }
    const Code& write_code(Event e) const {return e==RepairWrite?clean[High]:merged_code;}
    void drive_phy() {
        d.phy_cmd_ready=15;d.phy_cpl_valid=d.phy_cpl_write=d.phy_cpl_error=0;
        for(unsigned l=0;l<lanes;++l) {
            d.phy_cpl_token[l]=0;pack(d.phy_cpl_rcode[l],Code{});
            const auto& f=flight[l];
            if(!f||!f->token||f->paid||f->due>cycle||
               (f->event==RepairWrite&&!release_repair)||(f->event==RmwWrite&&!release_patch))continue;
            const bool wr=operation[f->event].wr, error=f->event==MediaLink;
            d.phy_cpl_valid|=1u<<l;d.phy_cpl_token[l]=*f->token;
            if(wr)d.phy_cpl_write|=1u<<l;
            if(error)d.phy_cpl_error|=1u<<l;
            if(!wr&&!error)pack(d.phy_cpl_rcode[l],f->snapshot);
        }
    }

    void check_header(Edge& e) {
        need(d.windows_ok&&!d.slice_protocol_fault&&!d.slice_parked&&!d.refresh_overdue&&
             !d.phy_protocol_fault&&!d.guard_protocol_fault&&!d.lane_guard_protocol_fault&&
             !d.router_protocol_fault&&!d.span_protocol_fault&&!d.patrol_protocol_fault,
             "unexpected window, slice, router, guard, patrol, or PHY diagnostic");
        need(d.storage_format==rs_format&&bool(d.media_open)==(format_takes==1&&!wrong)&&
             bool(d.media_format_fault)==(format_takes==1&&wrong)&&
             bool(d.media_format_ready)==(format_takes==0)&&
             bool(d.format_take)==bool(d.media_format_valid&&d.media_format_ready),
             "registered format on this exact edge differs from trusted one-shot declaration");
        e.format=d.format_take;
        if(e.format)need(!format_takes&&d.media_format==(wrong?0u:rs_format)&&!d.media_open,
                         "declared format changed, repeated, or mounted on its acceptance edge");
        if(!d.media_open) {
            need(!d.slice_req_ready&&!d.slice_rsp_valid&&!d.fg_req_valid&&!d.fg_rsp_valid&&
                 !d.span_run_ready&&!d.span_rsp_valid&&!d.span_busy&&!d.child_run_valid&&!d.child_rsp_valid&&
                 !d.scrub_req_valid&&!d.scrub_rsp_valid&&!d.native_req_valid&&!d.native_rsp_valid,
                 "unmounted actual records, patrol state, native or paired guard work escaped closure");
            for(unsigned l=0;l<lanes;++l)need(!d.lane_req_valid[l],"unmounted router exposed native guard input");
            if(d.slice_req_valid==3)++cold_records;
            if(d.span_run_valid)++cold_span;
        }
        if(repair_owed()&&state[Patch].guard) {
            need(!bit(d.native_req_valid,high_lane)&&!bit(d.slice_rsp_valid,1)&&!d.span_rsp_valid&&
                 !bit(d.phy_cpl_valid,high_lane)&&!returned[RepairWrite]&&backing[High]==initial[High],
                 "booked same-beat masked writer bypassed real pending SCRUB or changed backing");
            ++repair_block;
        }
        if(patch_owed()) {
            need(!bit(d.slice_rsp_valid,1)&&!bit(d.phy_cpl_valid,high_lane)&&
                 !returned[RmwWrite]&&backing[High]==clean[High],
                 "unpaid physical masked WRITE published/changed the complete merged image");
            ++patch_block;
        }
    }

    void check_slices(Edge& e) {
        for(unsigned s=0;s<slices;++s) {
            const bool in=bit(d.slice_req_valid,s), ready=bit(d.slice_req_ready,s), out=bit(d.slice_rsp_valid,s);
            need(in==offered[s].has_value(),"test offer vanished or unsolicited actual record VALID");
            if(active[s])need(!ready,"genuinely owned slice advertised a fresh slot before its held result paid");
            if(in) {
                const auto t=*offered[s];const auto& q=request[t];
                need(q.slice==s&&!state[t].admitted&&d.slice_req_addr[s]==q.addr&&d.slice_req_id[s]==q.id&&
                     d.slice_req_partition[s]==q.part&&bit(d.slice_req_write,s)==q.wr&&
                     bit(d.slice_req_poison,s)==q.poison&&d.slice_req_strobe[s]==q.strobes&&
                     unpack<64>(d.slice_req_data[s])==operand(t),"held external record lost exact full identity or operand");
                if(ready) {
                    need(d.media_open&&!active[s]&&!wrong,"capture occurred without own available mounted slot");
                    if(t==Patch||t==Young)need(repair_owed(),"equal-ID record did not enter against actual old repair debt");
                    if(t==ZeroMask)need(state[Young].retired&&!out,"younger same-slice no-op overwrote old pending receipt");
                    e.intake[s]=t;
                } else if(t==ZeroMask&&active[s]==Young&&out) {
                    ++queued_block;
                }
            }
            if(held[s])need(out,"backpressured upper result withdrew before actual READY");
            if(!out)continue;
            need(active[s].has_value(),"upper result lacked a previously captured real slice owner");
            const auto t=*active[s];const auto& q=request[t];const auto& st=state[t];
            const bool failed=q.outcome!=Okay;
            const Receipt got{d.slice_rsp_id[s],d.slice_rsp_addr[s],unpack<64>(d.slice_rsp_data[s]),
                              bit(d.slice_rsp_error,s),bit(d.slice_rsp_poison,s)};
            need(st.admitted&&st.accepted_at<cycle&&!st.retired&&
                 (q.outcome==LocalReject?(!st.escrow&&!st.guard&&!st.returned):st.returned)&&
                 got==Receipt{q.id,q.addr,expected_data(t),failed,failed}&&(!held[s]||*held[s]==got),
                 "record result lost actual lower payment, original full address/ID, data or error/poison");
            if(t==Young) {
                need(repair_owed()&&state[Patch].guard&&!bit(d.slice_rsp_valid,1),
                     "younger peer data did not advance before actual older repair and foreground WRITE");
                if(bit(d.slice_rsp_ready,s))++early_peer;
                else ++young_hold;
            }
            if(t==Patch)need(paid[RmwWrite]&&returned[RmwWrite]&&backing[High]==merged_code,
                              "upper WRITE result was not backed by the actual full merged stored word");
            if(t==ZeroMask)need(backing[Low]==initial[Low],"genuine lower no-op changed sentinel media");
            if(q.outcome==LocalReject)need(backing[High]==merged_code&&backing[Low]==initial[Low],
                                           "locally refused data changed the high or low legal media alias");
            e.result[s]=got;
            if(bit(d.slice_rsp_ready,s))e.retire[s]=t;
        }
        if(e.intake[0]&&e.intake[1]) {
            need(*e.intake[0]==Young&&*e.intake[1]==Patch&&
                 request[*e.intake[0]].id==request[*e.intake[1]].id&&high_lane!=stripe(low),
                 "unexpected parallel equal-ID ownership pair");
            ++equal_intake;
        }
    }

    Event terminal_event(Tx t) const {
        switch(t) {
            case Patch:return RmwWrite;
            case Young:return PeerRead;
            case UeRead:return MediaUe;
            case LinkRead:return MediaLink;
            case HighReadback:return FinalHigh;
            case LowReadback:return FinalLow;
            default:return Events;
        }
    }
    void check_guard(Edge& e) {
        for(unsigned s=0;s<slices;++s) {
            const bool v=bit(d.fg_req_valid,s), r=bit(d.fg_req_ready,s);
            if(held_fg[s])need(v,"actual lower request withdrew while escrow was stalled");
            if(v) {
                need(active[s].has_value(),"lower grant without captured typed slice record");
                const auto t=*active[s];const auto& q=request[t];const auto& st=state[t];
                const Lower got{bit(d.fg_req_write,s),d.fg_req_beat[s],d.fg_req_tag[s],
                                unpack<64>(d.fg_req_data[s]),d.fg_req_strobe[s]};
                need(q.outcome!=LocalReject&&st.admitted&&st.accepted_at<cycle&&!st.escrow&&
                     got==Lower{q.wr,unsigned(q.addr>>6),q.id,q.wr?operand(t):Beat{},q.strobes}&&
                     (!held_fg[s]||*held_fg[s]==got),
                     "lower offer reached from locally denied tuple or narrowed full 26-bit beat/tag/bytes");
                e.fg_offer[s]=got;
                if(r)e.fg_take[s]=t;
            }
            if(bit(d.fg_rsp_valid,s)) {
                need(active[s].has_value(),"unowned lower response before typed slice record");
                const auto t=*active[s];const auto& q=request[t];const auto& st=state[t];
                const auto last_event=terminal_event(t);
                need(q.outcome!=LocalReject&&st.guard&&!st.returned&&st.guard_at<cycle&&
                     (t==ZeroMask||(last_event!=Events&&returned[last_event]&&paid[last_event]))&&
                     d.fg_rsp_tag[s]==q.id&&bit(d.fg_rsp_write,s)==q.wr&&
                     bit(d.fg_rsp_error,s)==(q.outcome!=Okay)&&!bit(d.fg_rsp_corrected,s)&&
                     unpack<64>(d.fg_rsp_data[s])==expected_data(t),
                     "actual lower terminal missed its private paid guard, direction, data/status or matched physical terminal");
                if(bit(d.fg_rsp_ready,s))e.fg_return[s]=t;
            }
        }
        for(unsigned l=0;l<lanes;++l) {
            const unsigned valid=d.lane_req_valid[l], taken=valid&d.lane_req_ready[l];
            need((taken&(taken-1))==0,"multiple actual bookings on one guard lane");
            for(unsigned c=0;c<slices+lanes;++c)if(bit(valid,c)) {
                if(c<slices) {
                    need(active[c].has_value(),"router reached actual lane without existing slice debt");
                    const auto t=*active[c];const auto& q=request[t];const auto& st=state[t];
                    need(q.outcome!=LocalReject&&st.escrow&&!st.guard&&st.escrow_at<cycle&&
                         l==stripe(q.addr)&&d.lane_req_local[l][c]==local(q.addr)&&
                         d.lane_req_op[l][c]==(q.wr?write:read)&&d.lane_req_tag[l][c]==q.id,
                         "registered router forgot its source namespace, 26-bit stripe/local beat, direction or tag");
                    if(bit(taken,c)) {
                        need(!e.guard_take[c],"same slice entered two real guarded lanes");
                        if(t==Patch)need(span.scrub_admitted&&repair_owed()&&!paid[RepairWrite],
                                          "upper masked WRITE did not truly book behind actual older repair");
                        e.guard_take[c]=t;
                    }
                } else {
                    need(d.media_open&&span.launched&&span.escrow_tag&&span.escrow_at<cycle&&!span.scrub_admitted&&
                         c==patrol_client&&l==high_lane&&d.lane_req_local[l][c]==local(last)&&
                         d.lane_req_op[l][c]==scrub&&d.lane_req_tag[l][c]==*span.escrow_tag,
                         "actual SCRUB admission lost owned original high beat or lower escrow");
                    if(bit(taken,c))e.scrub_guard=true;
                }
            }
        }
    }

    bool native_owner(Event x) const {
        if(x==ScanRead)return span.scrub_admitted;
        if(x==RepairWrite)return span.scrub_admitted&&returned[ScanRead]&&paid[ScanRead];
        const auto owner=operation[x].owner;
        if(!state[owner].guard)return false;
        switch(x) {
            case PeerRead:return repair_owed();
            case RmwRead:return returned[RepairWrite]&&paid[RepairWrite]&&backing[High]==clean[High];
            case RmwWrite:return returned[RmwRead]&&paid[RmwRead];
            case FinalHigh: case FinalLow:
                return state[WrongWindow].retired&&state[UeRead].retired&&state[LinkRead].retired;
            default:return true;
        }
    }
    void check_native(Edge& e) {
        for(unsigned l=0;l<lanes;++l) {
            if(bit(d.native_req_valid,l)) {
                need(d.media_open&&!flight[l]&&cursor[l]<order_count[l],"unowned, duplicate or premature native offer");
                const auto x=order[l][cursor[l]];const auto& a=operation[x];
                const auto want=a.wr?(x==RepairWrite?value[High]:merged):Beat{};
                need(native_owner(x)&&!accepted[x]&&stripe(address[a.image])==l&&
                     d.native_req_beat[l]==local(address[a.image])&&bit(d.native_req_write,l)==a.wr&&
                     unpack<64>(d.native_req_data[l])==want,
                     "actual native request did not preserve owned exact local address, sequencing or full write bytes");
                if(bit(d.native_req_ready,l))
                    e.native_take[l]=Flight{x,unsigned(d.native_req_tag[l]),std::nullopt,0,false,{}};
            }
            if(bit(d.native_rsp_valid,l)) {
                need(flight[l]&&flight[l]->paid,"native result lacked previously accepted true PHY return");
                const auto& f=*flight[l];const auto& a=operation[f.event];
                need(!returned[f.event]&&d.native_rsp_tag[l]==f.native_tag&&bit(d.native_rsp_write,l)==a.wr&&
                     bit(d.native_rsp_corrected,l)==a.corrected&&bit(d.native_rsp_error,l)==a.error&&
                     unpack<64>(d.native_rsp_data[l])==expected_native_read(f.event),
                     "native result lost exact accepted lane/tag/direction or independently expected RS1/error bytes");
                if(bit(d.native_rsp_ready,l))e.native_return[l]=f.event;
            }
        }
    }
    void check_phy(Edge& e) {
        for(unsigned l=0;l<lanes;++l) {
            if(bit(d.phy_cmd_valid&d.phy_cmd_ready,l)) {
                const unsigned op=d.phy_cmd_op[l],bank=d.phy_cmd_bank[l],row=d.phy_cmd_row[l],col=d.phy_cmd_col[l];
                const unsigned tok=d.phy_cmd_token[l];
                const auto code=unpack<72>(d.phy_cmd_wcode[l]);
                need(bank<8&&op<=Ref,"unknown modeled physical command/bank");
                const auto open=rows[l][bank];
                if(op==Rd||op==Wr) {
                    need(d.media_open&&flight[l]&&!flight[l]->token&&open&&*open==row,
                         "actual physical CAS lacked previous exact native debt or open row");
                    const auto& f=*flight[l];const auto& a=operation[f.event];
                    const Wide physical=((Wide(row)*8+bank)*64+col)*256+64*l;
                    need(physical==address[a.image]&&((op==Wr)==a.wr)&&!cas_seen[f.event]&&
                         code==(a.wr?write_code(f.event):Code{})&&backing[a.image]==expected_old_code(f.event),
                         "physical DATA address/op/exact 576-bit write word or prior model media disagreed");
                    const Code snapshot=a.wr?code:backing[a.image];
                    e.cas[l]=Cas{tok,snapshot};
                } else {
                    need(tok==0&&code==Code{},"maintenance carried a data token or codeword");
                    if(op==Act){need(!open,"ACT into already opened bank");e.act_bank[l]=bank;e.act_row[l]=row;}
                    else if(op==Pre){need(open.has_value(),"PRE into closed bank");e.pre_bank[l]=bank;}
                    else {need(!open,"REF into still open bank");e.refresh[l]=true;}
                }
            }
            if(bit(d.phy_cpl_valid,l)) {
                need(flight[l]&&flight[l]->token&&bit(d.phy_cpl_ready,l),
                     "physical model offered an unowned or blocked terminal");
                const auto& f=*flight[l];const auto& a=operation[f.event];
                const bool link_error=f.event==MediaLink;
                need(cas_seen[f.event]&&!paid[f.event]&&!f.paid&&f.due<=cycle&&
                     d.phy_cpl_token[l]==*f.token&&bit(d.phy_cpl_write,l)==a.wr&&
                     bit(d.phy_cpl_error,l)==link_error&&
                     unpack<72>(d.phy_cpl_rcode[l])==(a.wr||link_error?Code{}:f.snapshot),
                     "physical completion failed to match actual live stripe/token/operation and recorded word");
                e.ack[l]=f.event;
            }
        }
    }

    RawLane raw_child(unsigned l) const {
        return {d.child_rsp_status[l],d.child_rsp_next[l],d.child_rsp_attempted[l],d.child_rsp_clean[l],
                d.child_rsp_repaired[l],bit(d.child_rsp_failed,l),d.child_rsp_failed_addr[l],
                d.child_rsp_port[l],d.child_rsp_elapsed[l]};
    }
    RawLane raw_projected(unsigned l) const {
        return {d.span_rsp_lane_status[l],d.span_rsp_lane_next_addr[l],d.span_rsp_lane_attempted[l],
                d.span_rsp_lane_clean[l],d.span_rsp_lane_repaired[l],bit(d.span_rsp_lane_failed_valid,l),
                d.span_rsp_lane_failed_addr[l],d.span_rsp_lane_port_status[l],d.span_rsp_lane_elapsed_cycles[l]};
    }
    void check_span(Edge& e) {
        need(bool(d.span_run_valid)==span.offered&&
             bool(d.span_take)==bool(d.span_run_valid&&d.span_run_ready),
             "active span driver and genuine public acceptance disagree");
        if(span.offered) {
            need(d.span_run_tag==span_tag&&d.span_run_start_addr==last&&d.span_run_end_addr==span_end()&&
                 d.span_run_max_attempts==1&&d.span_run_max_lane_cycles==span_cycles&&d.span_run_gap_cycles==span_gap,
                 "immutable true span offer changed full 33-bit input crossing/wrong tuple");
            if(d.span_take) {
                need(d.media_open&&!wrong&&!span.active&&!span.retired,"span accepted while closed or an old result remained");
                e.span=true;
            }
        }
        need(bool(d.span_busy)==span.active,"scope owner's registered busy disagrees");
        if(span.active)need(!d.span_run_ready&&d.span_rsp_launch_mask==(span.launched?span_mask:0)&&
             d.span_rsp_receipt_mask==(span.child?span_mask:0),
             "active scope owner's registered launched/paid masks disagree");
        need(!(d.child_run_valid&~span_mask)&&!(d.child_run_fire&~d.child_run_valid)&&
             !(d.scrub_req_valid&~span_mask)&&!(d.scrub_rsp_valid&~span_mask)&&
             !(d.scrub_rsp_fire&~d.scrub_rsp_valid)&&
             !(d.child_rsp_valid&~span_mask)&&d.child_rsp_fire==d.child_rsp_valid,
             "unused lane emitted hidden span/patrol work or local debt");
        if(d.child_run_valid) {
            need(span.active&&!span.launched&&d.child_run_tag[high_lane]==span_tag&&
                 d.child_run_start[high_lane]==0x3fffffc0u&&d.child_run_end[high_lane]==0x40000000u&&
                 d.child_run_cap[high_lane]==1&&d.child_run_cycles[high_lane]==span_cycles&&
                 d.child_run_gap[high_lane]==span_gap,"span did not drive the actual last local lane interval");
            e.child_run=d.child_run_fire!=0;
        }
        if(d.scrub_req_valid) {
            need(span.launched&&!span.escrow_tag&&bit(d.scrub_req_zero,high_lane)&&
                 d.scrub_req_op[high_lane]==scrub&&d.scrub_req_beat[high_lane]==last/64,
                 "actual SCRUB lower tuple discarded the true last physical beat");
            e.scrub_lower=bit(d.scrub_req_ready,high_lane);
            e.scrub_tag=d.scrub_req_tag[high_lane];
        }
        if(d.scrub_rsp_valid) {
            need(span.scrub_admitted&&!span.scrub_paid&&returned[RepairWrite]&&paid[RepairWrite]&&
                 d.scrub_rsp_tag[high_lane]==*span.escrow_tag&&d.scrub_rsp_op[high_lane]==scrub&&
                 bit(d.scrub_rsp_zero,high_lane)&&bit(d.scrub_rsp_corrected,high_lane)&&
                 !bit(d.scrub_rsp_error,high_lane),"actual SCRUB corrected receipt preceded matching physical repair");
            e.scrub_rsp=d.scrub_rsp_fire!=0;
        }
        if(d.child_rsp_fire) {
            const auto raw=raw_child(high_lane);
            need(span.active&&span.launched&&span.scrub_paid&&!span.child&&d.child_rsp_tag[high_lane]==span_tag&&
                 raw==RawLane{0,0x40000000u,1,0,1,false,0,0,raw.elapsed}&&
                 raw.elapsed>0&&raw.elapsed<span_cycles,"actual child did not report one paid repair at aperture end");
            e.child_rsp=raw;
        }
        if(span.held)need(d.span_rsp_valid,"actual aggregate tuple withdrew under READY low");
        if(d.span_rsp_valid) {
            const SpanReceipt raw{d.span_rsp_tag,d.span_rsp_status,d.span_rsp_start_addr,d.span_rsp_end_addr,
                d.span_rsp_plan_end_addr,d.span_rsp_target_mask,d.span_rsp_launch_mask,d.span_rsp_receipt_mask,
                d.span_rsp_total_attempted,d.span_rsp_total_clean,d.span_rsp_total_repaired,
                {raw_projected(0),raw_projected(1),raw_projected(2),raw_projected(3)}};
            need(span.active&&span.child&&span.scrub_paid&&!span.retired&&
                 raw==SpanReceipt{span_tag,0,last,end,end,span_mask,span_mask,span_mask,1,0,1,
                                 {RawLane{},RawLane{},RawLane{},*span.child}}&&
                 (!span.held||*span.held==raw),
                 "joined held real span receipt altered full 33-bit range, masks or exact raw child result");
            e.span_head=raw;
            if(d.span_rsp_ready) {
                need(span.held&&state[HighReadback].retired&&state[LowReadback].retired,
                     "span accepted before independent actual readbacks during the held receipt");
                e.span_rsp=true;
            }
        }
    }

    void commit(const Edge& e) {
        if(e.format){++format_takes;d.media_format_valid=0;}
        if(e.span){span.active=true;span.offered=false;d.span_run_valid=0;++span_takes;}
        if(e.child_run){span.launched=true;++child_runs;}
        if(e.scrub_lower){span.escrow_tag=e.scrub_tag;span.escrow_at=cycle;}
        if(e.scrub_guard){span.scrub_admitted=true;++guard_takes;}
        if(e.scrub_rsp){span.scrub_paid=true;++scrub_returns;}
        if(e.child_rsp){span.child=*e.child_rsp;++child_returns;}
        if(e.span_head&&!e.span_rsp){span.held=e.span_head;++span_hold;}
        if(e.span_rsp){span.active=false;span.retired=true;span.held.reset();++span_results;}
        for(unsigned s=0;s<slices;++s) {
            if(e.intake[s]) {
                const auto t=*e.intake[s];
                state[t].admitted=true;state[t].accepted_at=cycle;active[s]=t;offered[s].reset();
                d.slice_req_valid&=~(1u<<s);++req_count[s];
            }
            if(e.fg_take[s]){
                const auto t=*e.fg_take[s];
                state[t].escrow=true;state[t].escrow_at=cycle;++fg_takes;held_fg[s].reset();
            } else if(e.fg_offer[s])held_fg[s]=e.fg_offer[s];
            if(e.guard_take[s]) {
                const auto t=*e.guard_take[s];
                state[t].guard=true;state[t].guard_at=cycle;++guard_takes;
            }
            if(e.fg_return[s]){
                const auto t=*e.fg_return[s];
                state[t].returned=true;++fg_returns;
                if(t==ZeroMask)++logical_noops;
            }
            if(e.result[s]&&!e.retire[s])held[s]=e.result[s];
            if(e.retire[s]) {
                const auto t=*e.retire[s];
                state[t].retired=true;
                if(request[t].outcome==LocalReject)++local_rejects;
                ++rsp_count[s];active[s].reset();held[s].reset();
            }
        }
        for(unsigned l=0;l<lanes;++l) {
            if(e.act_bank[l])rows[l][*e.act_bank[l]]=e.act_row[l];
            if(e.pre_bank[l])rows[l][*e.pre_bank[l]].reset();
            if(e.refresh[l]&&wrong&&format_takes&&!e.format)++ref_count[l];
            if(e.native_take[l]) {
                const auto& f=*e.native_take[l];
                flight[l]=f;accepted[f.event]=true;++cursor[l];
            }
            if(e.cas[l]) {
                auto& f=*flight[l];const auto& c=*e.cas[l];
                f.token=c.token;f.due=cycle+4;f.snapshot=c.code;cas_seen[f.event]=true;
                if(operation[f.event].wr)++writes;else ++reads;
            }
            if(e.ack[l]){
                auto& f=*flight[l];const auto e_id=*e.ack[l];const auto& op=operation[e_id];
                if(op.wr)backing[op.image]=f.snapshot;
                if(e_id==MediaLink)++phy_errors;
                ++phy_acks;f.paid=true;paid[e_id]=true;
            }
            if(e.native_return[l]){
                const auto x=*e.native_return[l];
                ++native_returns;if(operation[x].error)++native_errors;
                returned[x]=true;flight[l].reset();
            }
        }
    }
    void tick() {
        need(cycle<5200,"bounded mounted P2/RS1 witness exhausted");
        d.clk=0;drive_phy();d.eval();
        Edge edge;
        if(!d.reset) {
            check_header(edge);check_slices(edge);check_guard(edge);
            check_native(edge);check_phy(edge);check_span(edge);
        }
        d.clk=1;d.eval();
        if(!d.reset)commit(edge);
        ++cycle;
        d.clk=0;drive_phy();d.eval();
    }
    void reset() {
        d.clk=0;d.reset=1;
        d.media_format_valid=d.media_format=0;
        d.slice_req_valid=d.slice_req_write=d.slice_req_poison=d.slice_rsp_ready=0;
        for(unsigned s=0;s<slices;++s) {
            d.slice_req_id[s]=0;d.slice_req_addr[s]=0;d.slice_req_partition[s]=0;
            d.slice_req_strobe[s]=0;pack(d.slice_req_data[s],Beat{});
        }
        d.foreground_busy_hint=d.span_run_valid=d.span_rsp_ready=0;
        d.span_run_tag=d.span_run_start_addr=d.span_run_end_addr=0;
        d.span_run_max_attempts=d.span_run_max_lane_cycles=d.span_run_gap_cycles=0;
        seed();step(6);d.reset=0;tick();
    }
    void offer(Tx t) {
        const auto& q=request[t];const unsigned s=q.slice;
        need(!offered[s]&&!bit(d.slice_req_valid,s)&&!state[t].admitted,
             "test tried to replace actual held live transaction offer");
        offered[s]=t;
        d.slice_req_valid|=1u<<s;
        d.slice_req_id[s]=q.id;d.slice_req_addr[s]=q.addr;d.slice_req_partition[s]=q.part;
        d.slice_req_strobe[s]=q.strobes;
        d.slice_req_write=(d.slice_req_write&~(1u<<s))|(unsigned(q.wr)<<s);
        d.slice_req_poison=(d.slice_req_poison&~(1u<<s))|(unsigned(q.poison)<<s);
        pack(d.slice_req_data[s],operand(t));
    }
    void offer_span() {
        need(!span.offered&&!span.active&&!span.retired,"test replaced actual held old span");
        span.offered=true;d.span_run_valid=1;d.span_run_tag=span_tag;
        d.span_run_start_addr=last;d.span_run_end_addr=span_end();
        d.span_run_max_attempts=1;d.span_run_max_lane_cycles=span_cycles;d.span_run_gap_cycles=span_gap;
    }
    void take(Tx t,unsigned hold=0) {
        const unsigned s=request[t].slice;
        until([&]{return active[s]==t&&held[s].has_value();},"exact owned slice result never became valid");
        step(hold);
        d.slice_rsp_ready|=1u<<s;tick();d.slice_rsp_ready&=~(1u<<s);
        need(state[t].retired&&!active[s]&&!held[s],"exact held externally owned result was not paid");
    }
    void isolated(Tx t) {
        offer(t);
        take(t,3);
    }

    void mounted() {
        phase="actual registered mount; genuine stripe three SCRUB at last legal beat";
        offer_span();step(5);
        d.media_format=rs_format;d.media_format_valid=1;
        until([&]{return d.media_open;},"trusted format never registered");
        until([&]{return repair_owed();},"actual final-beat matched physical repair WRITE never became owed");
        need(span.scrub_admitted&&paid[ScanRead]&&returned[ScanRead]&&
             !span.scrub_paid&&backing[High]==initial[High]&&cas_seen[RepairWrite],
             "repair debt was not the real independent RS decode/re-encode on the top physical beat");

        phase="separate equal-ID slice slots; younger peer pays while upper masked WRITE is physically blocked";
        offer(Patch);offer(Young);
        until([&]{return state[Patch].guard&&state[Young].guard&&held[0];},
              "genuine distinct lane admissions or younger prepared peer result missing");
        offer(ZeroMask);
        step(8);
        need(equal_intake==1&&repair_owed()&&held[0]&&active[0]==Young&&active[1]==Patch&&
             offered[0]==ZeroMask&&!state[ZeroMask].admitted&&queued_block>=8&&young_hold>=8,
             "same exact young result was not backed up independently of a genuine old repair and queued offer");
        take(Young);
        need(early_peer==1&&repair_owed()&&!state[Patch].returned&&!state[ZeroMask].admitted,
             "independent actual younger result did not pay before older repair or had same-edge reuse");
        take(ZeroMask,4);
        need(logical_noops==1&&repair_owed()&&state[ZeroMask].guard&&backing[Low]==initial[Low]&&
             reads==2&&writes==1,"true guard zero-mask no-op issued native data traffic or changed low sentinel");

        phase="real repair pay, then real read-old/merged WRITE; keep aggregate result held independently";
        release_repair=true;
        until([&]{return patch_owed();},"same-beat masked update did not make actual later full physical WRITE");
        step(9);
        until([&]{return span.held.has_value();},"actual scope did not join a separately paid repaired raw result");
        need(patch_owed()&&patch_block>=9&&!paid[RmwWrite]&&backing[High]==clean[High]&&
             span.scrub_paid&&paid[RepairWrite]&&paid[RmwRead],
             "actual repaired old data, checked read-before-write or separate held aggregate disappeared");
        release_patch=true;
        take(Patch,5);

        phase="locally denied full-width alias, unaligned, wrong partition, poison and wrong slice";
        isolated(AliasWrite);isolated(Unaligned);isolated(WrongPartition);isolated(Poisoned);isolated(WrongWindow);
        need(local_rejects==5&&fg_takes==3&&fg_returns==3&&guard_takes==4&&reads==3&&writes==2&&
             span.held&&backing[High]==merged_code&&backing[Low]==initial[Low],
             "one of five real local typed rejects issued a lower request or changed accessible backing");

        phase="genuine bounded RS uncorrectable and distinct exactly matched physical link error";
        isolated(UeRead);isolated(LinkRead);
        need(native_errors==2&&phy_errors==1&&returned[MediaUe]&&returned[MediaLink]&&
             backing[Uncorrectable]==initial[Uncorrectable]&&backing[Transport]==initial[Transport],
             "actual qualified media/transport errors rewrote storage or were falsely local");

        phase="fresh full upper and lower readback with unchanged held 33-bit span result";
        isolated(HighReadback);isolated(LowReadback);
        d.span_rsp_ready=1;tick();d.span_rsp_ready=0;step(5);
        auto wanted=initial;wanted[High]=merged_code;
        need(span.retired&&span_takes==1&&child_runs==1&&child_returns==1&&scrub_returns==1&&span_results==1&&
             span_hold>=20&&repair_block>=8&&patch_block>=9&&early_peer==1&&equal_intake==1&&
             req_count==std::array<unsigned,slices>{4,8}&&rsp_count==req_count&&
             fg_takes==7&&fg_returns==7&&guard_takes==8&&logical_noops==1&&local_rejects==5&&
             reads==7&&writes==2&&phy_acks==9&&native_returns==9&&native_errors==2&&phy_errors==1&&
             cursor==order_count&&backing==wanted&&!d.slice_req_valid&&!d.slice_rsp_valid&&!d.span_busy,
             "final real upper, lower, lane, media or protected-sentinel accounting differed");
        for(unsigned t=0;t<TxCount;++t) {
            const auto& st=state[t];const bool forwarded=request[t].outcome!=LocalReject;
            need(st.admitted&&st.retired&&st.escrow==forwarded&&st.guard==forwarded&&st.returned==forwarded,
                 "independent record provenance did not strictly separate local and native outcomes");
        }
        for(unsigned n=0;n<Events;++n)need(accepted[n]&&cas_seen[n]&&paid[n]&&returned[n],
                                          "planned exact physical event omitted an actual acceptance or payment");
        for(unsigned l=0;l<lanes;++l)need(!flight[l],"actual held native debt left behind");
        std::cout<<"PASS hbm3e_banked_guarded_rs_p2_backing_mounted checks="<<checks<<" cycles="<<cycle
                 <<" slice0_takes="<<req_count[0]<<" slice1_takes="<<req_count[1]
                 <<" slice0_receipts="<<rsp_count[0]<<" slice1_receipts="<<rsp_count[1]
                 <<" equal_id_takes="<<equal_intake<<" old_repair_block="<<repair_block
                 <<" younger_hold="<<young_hold<<" queued_noop_block="<<queued_block
                 <<" peer_paid_old_owed="<<early_peer<<" merged_write_hold="<<patch_block
                 <<" fg_guards="<<fg_takes<<" fg_returns="<<fg_returns<<" lane_admits="<<guard_takes
                 <<" logical_noops="<<logical_noops<<" local_rejects="<<local_rejects
                 <<" span_takes="<<span_takes<<" child_launches="<<child_runs<<" child_receipts="<<child_returns
                 <<" scrub_returns="<<scrub_returns<<" span_receipts="<<span_results<<" span_hold="<<span_hold
                 <<" phy_reads="<<reads<<" phy_writes="<<writes<<" phy_acks="<<phy_acks
                 <<" phy_errors="<<phy_errors<<" native_returns="<<native_returns<<" native_errors="<<native_errors
                 <<" upper_readbacks=1 lower_readbacks=1\n";
    }
    void wrong_first() {
        phase="wrong first format; held authentic slice records and malformed span (no fake receipt)";
        offer(Patch);offer(Young);offer_span();
        d.slice_rsp_ready=3;d.span_rsp_ready=1;step(7);
        d.media_format=0;d.media_format_valid=1;
        until([&]{return d.media_format_fault;},"actual wrong first declaration never became sticky");
        d.media_format=rs_format;d.media_format_valid=1;
        until([&]{return ref_count[0]&&ref_count[1]&&ref_count[2]&&ref_count[3];},
              "closed wrong-first data/record gates blocked an actual REF lane");
        step(8);
        need(!d.media_open&&!d.media_format_ready&&d.media_format_fault&&d.media_format_valid&&
             d.media_format==rs_format&&d.slice_req_valid==3&&offered[0]==Young&&offered[1]==Patch&&
             d.span_run_valid&&span.offered&&cold_records>=16&&cold_span==cold_records&&
             format_takes==1&&req_count==std::array<unsigned,slices>{}&&rsp_count==req_count&&
             !fg_takes&&!fg_returns&&!guard_takes&&!reads&&!writes&&!native_returns&&!phy_acks&&
             !span_takes&&!child_runs&&!child_returns&&!span_results&&backing==initial,
             "wrong format booked hidden records/PHY demand, fabricated a malformed-span result or reopened");
        std::cout<<"PASS hbm3e_banked_guarded_rs_p2_backing_wrong_first checks="<<checks<<" cycles="<<cycle
                 <<" format_takes="<<format_takes<<" format_fault="<<unsigned(d.media_format_fault)
                 <<" held_records="<<cold_records<<" held_bad_span="<<cold_span
                 <<" slice_takes=0 slice_receipts=0 span_takes=0 span_receipts=0 lane_admits=0"
                 <<" phy_reads="<<reads<<" phy_writes="<<writes<<" native_returns="<<native_returns
                 <<" ref0="<<ref_count[0]<<" ref1="<<ref_count[1]<<" ref2="<<ref_count[2]<<" ref3="<<ref_count[3]<<'\n';
        // Denied VALID offers are not canceled/replaced before process exit.
    }
public:
    explicit Bench(bool wrong_first):wrong(wrong_first){}
    void run(){reset();if(wrong)wrong_first();else mounted();d.final();}
};
} // namespace

int main(int argc,char** argv) {
    const bool wrong=argc==2&&std::string(argv[1])=="--wrong-first";
    if(argc!=1&&!wrong){std::cerr<<"unknown P97 fixture mode\n";return 2;}
    Verilated::commandArgs(argc,argv);
    try{Bench demo(wrong);demo.run();return 0;}
    catch(const std::exception& e){std::cerr<<"FAIL hbm3e_banked_guarded_rs_p2_backing "<<e.what()<<'\n';return 1;}
}

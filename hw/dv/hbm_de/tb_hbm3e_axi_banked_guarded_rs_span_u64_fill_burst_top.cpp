// SPDX-License-Identifier: Apache-2.0
// Directed host/PHY model for P102; real host, guard, and native terminals.
#include "Vtb_hbm3e_axi_banked_guarded_rs_span_u64_fill_burst_top.h"
#include <verilated.h>

#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Addr=std::uint64_t;
using Byte=std::uint8_t;
using Beat=std::array<Byte,64>;
using Code=std::array<Byte,72>;
using DUT=Vtb_hbm3e_axi_banked_guarded_rs_span_u64_fill_burst_top;
constexpr Addr lo=0x3000, hi=0x3040, end=0x3080, peer=0x3140, outside=0x32c0;
constexpr unsigned bulk_id=0x5a, peer_id=0x91, source_id=0xa2, scalar_id=0x37;
constexpr std::uint32_t epoch=0x0102005a, next_epoch=0x0103005a;
constexpr auto full=~std::uint64_t(0);
constexpr unsigned okay=0, slverr=2, read=0, write=1, rs_format=1, media_error=2, no_write=4;
constexpr unsigned lane(Addr a){return unsigned((a>>6)&3);}
constexpr unsigned beat(Addr a){return unsigned(a>>6);}
constexpr unsigned local(Addr a){return unsigned(a>>8);}
constexpr bool bit(std::uint64_t mask,unsigned k){return (mask>>k)&1;}
enum Mode { Mounted, UpperZero, UpperError, WrongFirst };
enum Tag { Old, Lower, Upper, Peer, ReadLower, ReadUpper, Tags, None };
enum Command { Act, Pre, Rd, Wr, Ref };
static_assert(lane(lo)==0&&lane(hi)==1&&lane(peer)==1&&lane(outside)==3);
#include "p102_rs_codeword_ref.hpp"

struct Event {
    Addr addr=0;
    Beat data{};
    bool wr=false, error=false, enabled=false, released=true;
    bool offered=false, guard=false, native=false, phy=false, returned=false, upstream=false;
    unsigned port=0, tag=0, native_tag=0;
    std::optional<unsigned> token;
    unsigned due=0;
    Code snapshot{};
};
struct HostWrite {
    Addr addr;
    unsigned len, w=0;
    bool aw=false, paid=false;
};
struct ReadBurst {
    unsigned id;
    Tag first, second;
    unsigned cursor=0;
    bool accepted=false, finished=false;
};
struct BFields {
    unsigned id;
    unsigned status;
    bool operator==(const BFields& x) const {return id==x.id&&status==x.status;}
};

class Bench {
    DUT d;
    const Mode mode;
    std::array<Event,Tags> events{};
    std::array<std::array<std::optional<unsigned>,8>,4> rows{};
    std::array<Tag,4> flights{None,None,None,None};
    std::array<unsigned,4> cold_refs{};
    Beat lo_init=pattern(0x31),hi_init=pattern(0x73),peer_init=pattern(0xa9),old_init=pattern(0xe7);
    Beat lo_write=pattern(0x4f),hi_write=pattern(0xb3),old_write=pattern(0x65);
    Code lo_mem=encode(lo_init),hi_mem=encode(hi_init),peer_mem=encode(peer_init),old_mem=encode(old_init);
    std::optional<HostWrite> host;
    std::optional<ReadBurst> reads;
    std::optional<BFields> until_b;
    unsigned cycle=0,checks=0,format_count=0,armed=0,expected_mask=0,genuine_b=0,binds=0;
    unsigned release_takes=0,release_checks=0,lower_hold=0,upper_hold=0,old_b_hold=0,final_b_hold=0;
    unsigned scalar_denials=0,scalar_aw=0,scalar_w=0,scalar_b=0,modes_read=0,modes_write=0,errors=0;
    unsigned qualified_capture=0,exact_guard_returns=0;
    bool expect_b_paid=false,waiting_scalar=false,scalar_settled=false,pending_scalar_terminal=false;
    std::string phase;
    void need(bool ok,const char* s) {
        ++checks;
        if(!ok)throw std::runtime_error("cycle="+std::to_string(cycle)+" phase="+phase+" "+s);
    }
    Code& data(Addr addr) {
        switch(addr){
            case lo: return lo_mem; case hi: return hi_mem; case peer: return peer_mem;
            case outside: return old_mem; default: throw std::logic_error("foreign memory cell");
        }
    }
    void add(Tag k,Addr addr,const Beat& bytes,bool wr,bool hold=false,bool error=false) {
        auto& e=events[k];need(!e.enabled,"fixture reused an existing ticket");
        e.addr=addr;e.data=bytes;e.wr=wr;e.error=error;e.enabled=true;e.released=!hold;
    }
    bool hold(Tag k) const {
        const auto& e=events[k];return e.token&&!e.phy&&!e.released;
    }
    unsigned prefix() const {return expected_mask==3?128:expected_mask==1?64:0;}
    template<class F> void until(F test,const char* s) {
        for(unsigned n=0;n<1100;++n){d.eval();if(test())return;tick();}
        need(false,s);
    }
    void step(unsigned n){while(n--)tick();}
    void drive_phy() {
        d.phy_cmd_ready=15;d.phy_cpl_valid=d.phy_cpl_write=d.phy_cpl_error=0;
        for(unsigned l=0;l<4;++l)if(flights[l]!=None){
            auto& e=events[flights[l]];
            if(!e.token||e.phy||!e.released||cycle<e.due)continue;
            d.phy_cpl_valid|=1u<<l;
            if(e.wr)d.phy_cpl_write|=1u<<l;
            if(e.error)d.phy_cpl_error|=1u<<l;
            d.phy_cpl_token[l]=*e.token;
            pack(d.phy_cpl_rcode[l],e.wr?Code{}:e.snapshot);
        }
    }
    void check_foreground() {
        need(!d.bulk_filter_deny_capture,"the actual bulk filter denied a scoped full source WRITE or legal unrelated write");
        for(unsigned c=0;c<4;++c){
            if(bit(d.bridge_req_valid,c)){
                Tag found=None;const Addr addr=Addr(d.bridge_req_beat[c])<<6;
                for(unsigned k=0;k<Tags;++k){
                    const auto& e=events[k];
                    if(e.enabled&&!e.offered&&e.addr==addr&&e.wr==(c==0)){
                        need(found==None,"ambiguous expected foreground transaction");found=Tag(k);
                    }
                }
                need(found!=None,"unowned or misrouted actual foreground demand");
                auto& e=events[found];
                need((e.wr ? c==0 : (c==1||c==2))&&
                     d.bridge_req_op[c]==(e.wr?write:read)&&d.bridge_req_strobe[c]==(e.wr?full:0)&&
                     unpack<64>(d.bridge_req_data[c])==(e.wr?e.data:Beat{}),
                     "actual foreground offer lost opcode, data or strobes");
                if(e.wr){
                    const unsigned needed=found==Upper?2:1;
                    need(host&&host->aw&&host->w>=needed,"foreground write lacked its accepted public W");
                }else{
                    need(reads&&reads->accepted&&(found==reads->first||found==reads->second),
                         "foreground read lacked the actual accepted original AR");
                    if(found==Peer)need(hold(Lower),"real peer demand not concurrent with held lower write");
                }
                if(bit(d.bridge_req_fire,c)){
                    e.port=c;e.tag=d.bridge_req_tag[c];e.offered=true;
                }
            }
            if(bit(d.bridge_rsp_fire,c)){
                Tag found=None;
                for(unsigned k=0;k<Tags;++k){
                    const auto& e=events[k];
                    if(e.offered&&e.returned&&!e.upstream&&e.port==c&&e.tag==d.bridge_rsp_tag[c]){
                        need(found==None,"ambiguous foreground return");found=Tag(k);
                    }
                }
                need(found!=None,"actual foreground response lacked an owned paid native return");
                auto& e=events[found];
                need(d.bridge_rsp_op[c]==(e.wr?write:read)&&!bit(d.bridge_rsp_corrected,c)&&
                     bit(d.bridge_rsp_error,c)==e.error&&unpack<64>(d.bridge_rsp_data[c])==(e.wr?Beat{}:e.data),
                     "actual foreground response changed exact typed bytes or media result");
                e.upstream=true;
                if(found==Lower||found==Upper){
                    need(d.lease_fill_rsp_fire,"lease observer missed canonical actual WR return");
                    ++exact_guard_returns;
                    if(!e.error)expected_mask|=found==Lower?1u:2u;
                }
            }
        }
        if(d.lease_fill_req_fire&&host&&host->addr==lo)
            need(bit(d.bridge_req_fire,0),"lease saw an invented WRITE request");
        if(d.bulk_filter_fill_capture){
            const auto k=qualified_capture?Upper:Lower;
            need(host&&host->addr==lo&&host->w==(k==Lower?1u:2u)&&qualified_capture<2&&
                 d.lease_permit_source_fill&&d.lease_permit_source_beat==beat(events[k].addr)&&
                 bit(d.exchange_req_fire,0)&&d.exchange_req_beat[0]==beat(events[k].addr)&&
                 d.exchange_req_op[0]==write&&d.exchange_req_strobe[0]==full&&
                 unpack<64>(d.exchange_req_data[0])==events[k].data,
                 "filter capture lacked the exact independently observed public W and beat permit");
            ++qualified_capture;
        }
        if(d.scalar_filter_deny_capture){
            need(waiting_scalar&&hold(Lower)&&scalar_aw==1&&scalar_w==1&&!scalar_denials&&
                 bit(d.exchange_req_fire,1)&&d.exchange_req_op[1]==write&&d.exchange_req_beat[1]==beat(hi)&&
                 d.exchange_req_strobe[1]==0xff00ULL,
                 "upper-source scalar denial did not come from the actual requested write");
            ++scalar_denials;pending_scalar_terminal=true;
        }
        if(bit(d.exchange_rsp_fire,1)){
            need(waiting_scalar&&pending_scalar_terminal&&bit(d.exchange_rsp_error,1)&&
                 !bit(d.exchange_rsp_corrected,1)&&d.exchange_rsp_op[1]==write&&
                 unpack<64>(d.exchange_rsp_data[1])==Beat{},
                 "denied scalar write altered the actual pre-filter typed receipt");
            pending_scalar_terminal=false;scalar_settled=true;
        }
    }
    void check_lanes() {
        for(unsigned l=0;l<4;++l){
            const unsigned mask=d.lane_guard_fire[l];
            need(!mask||!(mask&(mask-1)),"one lane admitted multiple actual guard requests");
            for(unsigned c=0;c<8;++c)if(bit(mask,c)){
                Tag found=None;
                for(unsigned k=0;k<Tags;++k){
                    const auto& e=events[k];
                    if(e.offered&&!e.guard&&lane(e.addr)==l&&e.port==c&&
                       local(e.addr)==d.lane_guard_beat[l][c]&&e.tag==d.lane_guard_tag[l][c]){
                        need(found==None,"ambiguous lane guard ticket");found=Tag(k);
                    }
                }
                need(found!=None&&d.lane_guard_op[l][c]==(events[found].wr?write:read),
                     "actual gate admitted a foreign stripe, address, op or tag");
                events[found].guard=true;
            }
            if(bit(d.lane_native_req_valid,l)){
                Tag found=None;
                for(unsigned k=0;k<Tags;++k){
                    const auto& e=events[k];
                    if(e.guard&&!e.native&&lane(e.addr)==l&&local(e.addr)==d.lane_native_req_beat[l]&&
                       e.wr==bit(d.lane_native_req_write,l)){
                        need(found==None,"ambiguous native lane offer");found=Tag(k);
                    }
                }
                need(found!=None,"native request lacked actual routed guard owner");
                auto& e=events[found];
                need(unpack<64>(d.lane_native_req_data[l])==(e.wr?e.data:Beat{}),"native request lost exact bytes");
                if(bit(d.lane_native_req_ready,l)){
                    need(flights[l]==None,"second outstanding native owner in one lane");
                    e.native=true;e.native_tag=d.lane_native_req_tag[l];flights[l]=found;
                }
            }
            if(bit(d.lane_native_rsp_valid,l)){
                const auto k=flights[l];need(k!=None,"actual native reply had no admitted debt");
                auto& e=events[k];
                need(e.phy&&!e.returned&&e.native_tag==d.lane_native_rsp_tag[l]&&
                     bit(d.lane_native_rsp_write,l)==e.wr&&bit(d.lane_native_rsp_error,l)==e.error&&
                     !bit(d.lane_native_rsp_corrected,l)&&
                     unpack<64>(d.lane_native_rsp_data[l])==(e.wr?Beat{}:e.data),
                     "native return lost accepted matching PHY identity or data");
                if(bit(d.lane_native_rsp_ready,l)){e.returned=true;flights[l]=None;}
            }
        }
    }
    void check_phy() {
        for(unsigned l=0;l<4;++l){
            if(bit(d.phy_cmd_valid&d.phy_cmd_ready,l)){
                const unsigned op=d.phy_cmd_op[l],bank=d.phy_cmd_bank[l],row=d.phy_cmd_row[l],col=d.phy_cmd_col[l];
                need(bank<8&&op<=Ref,"invalid physical command ID");
                auto& open=rows[l][bank];
                const auto cw=unpack<72>(d.phy_cmd_wcode[l]);
                if(op==Wr||op==Rd){
                    const auto k=flights[l];need(k!=None,"physical data command before actual native acceptance");
                    auto& e=events[k];
                    need(!e.token&&open&&*open==row&&op==(e.wr?Wr:Rd)&&
                         local(e.addr)==(row*8+bank)*64+col&&cw==(e.wr?encode(e.data):Code{}),
                         "physical command did not match actual striped open address and independent codeword");
                    if(k==Peer)need(hold(Lower),"peer physical read did not overlap actual lower debt");
                    e.token=d.phy_cmd_token[l];e.due=cycle+4;e.snapshot=e.wr?cw:data(e.addr);
                    if(e.wr)++modes_write;else ++modes_read;
                }else{
                    need(!d.phy_cmd_token[l]&&cw==Code{},"nondata command had a payload or data identity");
                    if(op==Act){need(!open,"activate into open modeled bank");open=row;}
                    else if(op==Pre){need(open.has_value(),"precharge of closed modeled bank");open.reset();}
                    else{
                        need(!open,"actual per-bank refresh targeted an open bank");
                        if(!d.media_open&&d.media_format_fault)++cold_refs[l];
                    }
                }
            }
            if(bit(d.phy_cpl_valid,l)){
                const auto k=flights[l];need(k!=None,"modeled completion attempted without real selected native");
                auto& e=events[k];
                need(e.token&&e.released&&cycle>=e.due&&!e.phy&&bit(d.phy_cpl_ready,l)&&
                     d.phy_cpl_token[l]==*e.token&&bit(d.phy_cpl_write,l)==e.wr&&
                     bit(d.phy_cpl_error,l)==e.error&&unpack<72>(d.phy_cpl_rcode[l])==(e.wr?Code{}:e.snapshot),
                     "actual model completion omitted native token, lane, direction or wait");
                if(e.wr&&!e.error)data(e.addr)=e.snapshot;
                if(e.error)++errors;
                e.phy=true;
            }
        }
    }
    void check_policy_before_sample() {
        need(d.fill_source_write_paid_mask==expected_mask&&d.fill_source_paid_prefix_bytes==prefix()&&
             bool(d.fill_source_write_paid)==(expected_mask==3)&&bool(d.fill_source_b_paid)==expect_b_paid,
             "paid bytes or B did not follow the earlier matching physical and public edges");
        need(bool(d.lease_w_fire)==bool(d.writer_w_take)&&
             bool(d.writer_w_take)==bool(d.s_wvalid&&d.s_wready)&&
             bool(d.lease_aw_fire)==bool(d.s_awvalid&&d.s_awready)&&
             bool(d.lease_b_fire)==bool(d.s_bvalid&&d.s_bready),
             "observed AW, W or B is not actual unchanged writer edge");
        if(d.loan_valid){
            need(mode==Mounted&&genuine_b==1&&expected_mask==3&&expect_b_paid&&d.fill_source_prepared&&
                 d.fill_lease_active&&d.loan_epoch==epoch&&d.loan_source_base==lo&&d.loan_source_end==end,
                 "loan advertised before both full physical credits and accepted exact B");
            need(bool(d.fill_bind_ready)==bool(d.loan_ready),"bind and loan owners can pay on different edges");
        }else need(!d.fill_bind_ready,"consumer bound without a real loan");
        if(hold(Lower)){
            need(!d.s_bvalid&&!d.fill_source_prepared&&!d.loan_valid&&expected_mask==0&&lo_mem==encode(lo_init),
                 "lower outstanding receipt advanced B/loan or backing before commit");
            ++lower_hold;
        }
        if(hold(Upper)){
            need(!d.s_bvalid&&!d.fill_source_prepared&&!d.loan_valid&&expected_mask==1&&hi_mem==encode(hi_init),
                 "upper outstanding receipt advanced B/loan or backing before commit");
            ++upper_hold;
        }
    }
    void check_public() {
        if(d.format_take){
            need(!format_count&&!d.media_open&&d.media_format==(mode==WrongFirst?0u:rs_format),
                 "format accepted a different first declaration");
            ++format_count;
        }
        if(d.fill_arm_valid&&d.fill_arm_ready){
            need(mode!=WrongFirst&&d.fill_arm_awid==bulk_id&&
                 ((!armed&&d.fill_arm_epoch==epoch)||
                  (mode==Mounted&&armed==1&&release_checks==1&&d.fill_arm_epoch==next_epoch)),
                 "wrong trusted arm");
            ++armed;
        }
        if(d.writer_aw_take){
            need(host&&!host->aw&&d.s_awid==bulk_id&&d.s_awaddr==host->addr&&
                 d.s_awlen==host->len&&d.s_awsize==6&&d.s_awburst==1&&!d.s_awlock,"incorrect actual bulk AW");
            if(host->addr==lo)need(armed==1,"selected address accepted before arm");
            host->aw=true;
        }
        if(d.writer_w_take){
            need(host&&host->aw&&host->w<=host->len&&bool(d.s_wlast)==(host->w==host->len),"unowned AXI W/WLAST");
            const bool tail=host->addr==lo&&host->w==1;
            const auto& expected=host->addr==outside?old_write:tail?hi_write:lo_write;
            need(d.s_wstrb==(tail&&mode==UpperZero?0:full)&&unpack<64>(d.s_wdata)==expected,
                 "actual public W/strobe did not match offered immutable bytes");
            if(tail)need(events[Lower].upstream&&expected_mask==1,"upper W accepted while lower native write was still owed");
            ++host->w;
        }
        if(d.s_bvalid){
            need(host&&host->aw&&host->w==host->len+1&&!host->paid,"original B not owned by its AW/W");
            const bool old=host->addr==outside;
            const unsigned status=!old&&mode==UpperError?slverr:okay;
            need(d.s_bid==bulk_id&&d.s_bresp==status,"original B lost same public ID or typed real status");
            if(old)need(events[Old].upstream&&!expect_b_paid&&expected_mask==0,"old same-ID B spent selected lease credit");
            else need(events[Lower].upstream&&(mode==UpperZero||events[Upper].upstream)&&
                      expected_mask==(mode==Mounted?3u:1u)&&!expect_b_paid&&!d.loan_valid&&!d.fill_source_prepared,
                      "selected B appeared before exact WRITE debt accounting or authorized early loan");
            const BFields now{unsigned(d.s_bid),unsigned(d.s_bresp)};
            if(until_b)need(*until_b==now,"held B changed its original envelope");
            if(d.s_bready){
                host->paid=true;until_b.reset();
                if(!old){++genuine_b;expect_b_paid=true;}
            }else until_b=now;
        }else need(!until_b,"unaccepted original B withdrew");
        if(d.pair_ar_take){
            need(reads&&!reads->accepted&&d.s_arid==reads->id&&d.s_araddr==events[reads->first].addr&&
                 d.s_arlen==(reads->second!=None?1u:0u),"wrong actual guarded read-pair AR");
            reads->accepted=true;
        }
        if(d.s_rvalid){
            need(reads&&reads->accepted&&!reads->finished,"actual reader response had no live AR");
            const auto k=reads->cursor?reads->second:reads->first;
            const bool last=reads->second==None||reads->cursor==1;
            need(k!=None&&events[k].upstream&&d.s_rid==reads->id&&d.s_rresp==okay&&
                 bool(d.s_rlast)==last&&unpack<64>(d.s_rdata)==events[k].data,
                 "actual guarded read did not deliver exact backing data/ID/RLAST");
            if(k==Peer)need(hold(Lower),"peer registered result missed the genuine lower WRITE hold");
            else need(d.s_bvalid&&!d.s_bready&&!expect_b_paid,"readback did not occur while exact B was held");
            if(d.s_rready){++reads->cursor;reads->finished=last;}
        }
        if(d.scalar_aw_take){
            need(waiting_scalar&&!scalar_aw&&d.s64_awaddr==hi+8&&d.s64_awid==scalar_id&&
                 !d.s64_awlen&&d.s64_awsize==3,"actual scalar AW lost exact upper word");
            ++scalar_aw;
        }
        if(d.scalar_w_take){
            need(waiting_scalar&&!scalar_w&&d.s64_wstrb==0xff00ULL&&d.s64_wlast,"actual scalar W lost word mask");
            ++scalar_w;
        }
        if(d.s64_bvalid){
            need(waiting_scalar&&scalar_settled&&scalar_denials==1&&!scalar_b&&
                 d.s64_bid==scalar_id&&d.s64_bresp==slverr&&hold(Lower),
                 "actual scalar denial B did not remain local while lower debt stayed held");
            if(d.s64_bready)++scalar_b;
        }
        if(d.loan_valid&&d.loan_ready){
            need(d.fill_bind_valid&&d.fill_bind_ready&&d.fill_bind_epoch==epoch&&!binds,"loan spent without exact bind");
            ++binds;
        }
        if(d.loan_release_valid&&d.loan_release_ready){
            need(binds==1&&!release_takes&&d.loan_release_epoch==epoch&&!d.fill_release_fire,
                 "lease release did not observe its separate exact result");
            ++release_takes;
        }
        if(d.fill_release_fire){
            need(release_takes==1&&!release_checks&&d.fill_lease_active&&d.fill_lease_epoch==epoch,
                 "checked release had no retained exact source owner");
            ++release_checks;expected_mask=0;expect_b_paid=false;
        }
    }
    void tick() {
        need(cycle<6800,"fixture did not finish in its independent cycle bound");
        d.clk=0;drive_phy();d.eval();
        need(!d.phy_protocol_fault&&!d.refresh_overdue&&!d.guard_protocol_fault&&!d.lane_guard_protocol_fault&&
             !d.router_protocol_fault&&!d.patrol_protocol_fault&&!d.span_protocol_fault&&!d.axi_write_protocol_fault&&
             !d.axi_read_protocol_fault&&!d.scalar_protocol_fault&&!d.fill_protocol_fault&&!d.exchange_filter_protocol_fault,
             "unexpected actual internal protocol fault");
        need(d.storage_format==rs_format&&bool(d.media_open)==(format_count&&mode!=WrongFirst)&&
             bool(d.media_format_fault)==(format_count&&mode==WrongFirst),"memory format / gate was not first-only");
        need(!d.span_take&&!d.span_rsp_valid&&!d.span_busy&&!d.scrub_req_valid&&!d.scrub_rsp_valid,
             "unrequested or overlapping maintenance acquired credit");
        if(d.span_run_valid)need(!d.span_run_ready&&!d.span_pool_disjoint,"an upper-only overlapping span advanced");
        if(!d.media_open)need(!d.writer_aw_take&&!d.writer_w_take&&!d.pair_ar_take&&!d.fill_arm_ready&&
                             !d.loan_valid&&!d.fill_bind_ready&&!d.s_bvalid&&!d.s_rvalid,"unmounted demand became visible");
        check_policy_before_sample();
        check_foreground();check_lanes();check_phy();
        const bool aw=d.writer_aw_take,w=d.writer_w_take,ar=d.pair_ar_take;
        const bool sa=d.scalar_aw_take,sw=d.scalar_w_take,fmt=d.format_take;
        const bool arm=d.fill_arm_valid&&d.fill_arm_ready,bind=d.fill_bind_valid&&d.fill_bind_ready;
        const bool rel=d.loan_release_valid&&d.loan_release_ready;
        check_public();
        d.clk=1;d.eval();++cycle;d.clk=0;
        if(aw)d.s_awvalid=0;if(w)d.s_wvalid=0;if(ar)d.s_arvalid=0;
        if(sa)d.s64_awvalid=0;if(sw)d.s64_wvalid=0;if(fmt)d.media_format_valid=0;
        if(arm)d.fill_arm_valid=0;if(bind)d.fill_bind_valid=0;if(rel)d.loan_release_valid=0;
        d.eval();
    }
    void init() {
        phase="reset";
        d.clk=0;d.reset=1;
        d.media_format_valid=0;d.media_format=0;
        d.s_awvalid=d.s_wvalid=d.s_bready=d.s_arvalid=d.s_rready=0;
        d.s_awaddr=d.s_araddr=0;d.s_awid=d.s_arid=0;d.s_awlen=d.s_arlen=0;
        d.s_awsize=d.s_arsize=6;d.s_awburst=d.s_arburst=1;d.s_awlock=d.s_arlock=0;
        d.s_wstrb=0;d.s_wlast=0;pack(d.s_wdata,Beat{});
        d.s64_awvalid=d.s64_wvalid=d.s64_bready=d.s64_arvalid=d.s64_rready=0;
        d.s64_awaddr=d.s64_araddr=0;d.s64_awid=d.s64_arid=0;d.s64_awlen=d.s64_arlen=0;
        d.s64_awsize=d.s64_arsize=3;d.s64_awburst=d.s64_arburst=1;d.s64_awlock=d.s64_arlock=0;
        d.s64_wstrb=0;d.s64_wlast=0;pack(d.s64_wdata,Beat{});
        d.fill_arm_valid=d.fill_bind_valid=d.loan_ready=d.loan_release_valid=0;
        d.fill_arm_epoch=d.fill_bind_epoch=d.loan_release_epoch=0;d.fill_arm_awid=0;
        d.foreground_busy_hint=d.span_run_valid=d.span_rsp_ready=0;
        d.span_run_start_addr=d.span_run_end_addr=0;
        d.span_run_tag=d.span_run_max_attempts=d.span_run_max_lane_cycles=d.span_run_gap_cycles=0;
        d.phy_cmd_ready=d.phy_cpl_valid=d.phy_cpl_write=d.phy_cpl_error=0;
        for(unsigned l=0;l<4;++l){d.phy_cpl_token[l]=0;pack(d.phy_cpl_rcode[l],Code{});}
        for(unsigned i=0;i<4;++i){d.eval();d.clk=1;d.eval();d.clk=0;}
        d.reset=0;d.eval();
        const std::array<Byte,8> parity{0xa9,0xdc,0x83,0xc2,0x20,0x87,0x5d,0x8b};
        Beat a{};for(unsigned k=0;k<a.size();++k)a[k]=Byte(k);
        const auto fixed=encode(a);
        need(std::equal(parity.begin(),parity.end(),fixed.begin()+64),"independent RS reference anchor disagrees");
        need(lo_mem!=hi_mem&&encode(lo_write)!=encode(hi_write)&&lo_mem!=encode(lo_write)&&hi_mem!=encode(hi_write),
             "two selected physical beats lack distinct sentinels");
    }
    void issue_aw(Addr a,unsigned len) {
        need(!host&&!d.s_awvalid,"public AW fixture changed existing offer");
        host=HostWrite{a,len};d.s_awvalid=1;d.s_awaddr=a;d.s_awlen=len;d.s_awid=bulk_id;
    }
    void offer_w(const Beat& data,std::uint64_t strobe,bool last) {
        need(!d.s_wvalid,"public W fixture changed existing offer");
        pack(d.s_wdata,data);d.s_wstrb=strobe;d.s_wlast=last;d.s_wvalid=1;
    }
    void offer_arm() {
        need(!d.fill_arm_valid&&!armed,"fixture retagged held arm");
        d.fill_arm_valid=1;d.fill_arm_awid=bulk_id;d.fill_arm_epoch=epoch;
    }
    void take_b() {
        need(host&&d.s_bvalid&&!d.s_bready,"fixture B accept without actual held terminal");
        d.s_bready=1;until([&]{return host->paid;},"no accepted original B");d.s_bready=0;host.reset();
    }
    void launch_read(unsigned id,Tag first,Tag second=None) {
        need(!reads&&!d.s_arvalid,"fixture overlapped unchecked AR");
        reads=ReadBurst{id,first,second};
        d.s_arvalid=1;d.s_arid=id;d.s_araddr=events[first].addr;d.s_arlen=second==None?0:1;
        d.s_rready=1;
    }
    void drain_read() {
        until([&]{return reads->finished;},"actual original AR had no exact R");
        reads.reset();d.s_rready=0;
    }
    void scalar_deny_upper() {
        waiting_scalar=true;d.s64_awvalid=d.s64_wvalid=d.s64_bready=1;
        d.s64_awaddr=hi+8;d.s64_awid=scalar_id;d.s64_wlast=1;d.s64_wstrb=0xff00ULL;
        pack(d.s64_wdata,pattern(0xdd));
        until([&]{return scalar_b==1;},"no genuine scalar denied B while lower debt was held");
        waiting_scalar=false;d.s64_bready=0;
        need(scalar_aw==1&&scalar_w==1&&scalar_denials==1&&scalar_settled&&hi_mem==encode(hi_init),
             "upper-word local reject accessed actual backing");
    }
    void positive() {
        phase="actual accepted old same-ID B still owed during new trusted arm";
        add(Old,outside,old_write,true);
        issue_aw(outside,0);offer_w(old_write,full,true);
        until([&]{return d.s_bvalid&&events[Old].upstream;},"old ordinary physical WRITE never paid");
        offer_arm();
        for(unsigned n=0;n<9;++n){
            step(1);need(d.s_bvalid&&d.s_bid==bulk_id&&!d.fill_source_b_paid&&!d.fill_source_write_paid_mask&&
                         !d.loan_valid,"old same numeric ID appeared to pay newer owner");
            ++old_b_hold;
        }
        need(armed==1&&old_mem==encode(old_write),"old actual owner/arm overlap did not occur");
        take_b();
        need(!d.fill_source_b_paid,"old accepted B gave the protected owner credit");
    }
    void selected() {
        phase="real exact two-beat AXI address and first owned WRITE";
        // A real trusted consumer is already asking for this exact source.
        // Its offer stays immutable through the final held B or parked case.
        d.fill_bind_valid=1;d.fill_bind_epoch=epoch;d.loan_ready=0;
        add(Lower,lo,lo_write,true,true);
        if(mode!=UpperZero)add(Upper,hi,hi_write,true,true,mode==UpperError);
        issue_aw(lo,1);offer_w(lo_write,full,false);
        until([&]{return host->w==1;},"first exact W was not accepted");
        offer_w(hi_write,mode==UpperZero?0:full,true);
        until([&]{return hold(Lower);},"lower native write did not expose actual held physical token");
        step(7);
        need(d.s_wvalid&&!d.s_wready&&host->w==1,"upper public W not held behind lower real debt");
        if(mode==Mounted){
            phase="independent actual peer read and denied scalar write while lower debt stays held";
            add(Peer,peer,peer_init,false);launch_read(peer_id,Peer);
            scalar_deny_upper();drain_read();
        }
        phase="settle actual lower WRITE, then classify upper W";
        events[Lower].released=true;
        until([&]{return host->w==2;},"upper W did not accept after lower pay");
        need(expected_mask==1&&lo_mem==encode(lo_write)&&hi_mem==encode(hi_init),"lower pay was not precisely one physical prefix");
        if(mode!=UpperZero){
            phase="actual upper native write terminal retained independently";
            until([&]{return hold(Upper);},"upper native write never reached an actual physical debt");
            step(9);events[Upper].released=true;
        }
        until([&]{return d.s_bvalid;},"no original matched AXI B");
        phase="hold original B after the selected native work settled";
        for(unsigned n=0;n<8;++n){
            step(1);need(d.s_bvalid&&!d.fill_source_b_paid&&!d.loan_valid,"held original B paid a loan early");
            ++final_b_hold;
        }
        if(mode==Mounted){
            phase="real two-beat original readback while matched B is still held";
            add(ReadLower,lo,lo_write,false);add(ReadUpper,hi,hi_write,false);launch_read(source_id,ReadLower,ReadUpper);
            drain_read();
            need(expected_mask==3&&hi_mem==encode(hi_write),"paid two-beat backing changed or was not both committed");
        }else{
            need(expected_mask==1&&hi_mem==encode(hi_init),"upper zero or failing write changed paid prefix or upper contents");
        }
        take_b();
    }
    void loan() {
        phase="held actual bind and loan, then real exact checked release";
        need(d.fill_bind_valid&&d.fill_bind_epoch==epoch&&!d.loan_ready,
             "trusted bound offer withdrew before the actual loan");
        for(unsigned n=0;n<11;++n){
            step(1);
            need(d.loan_valid&&d.loan_epoch==epoch&&d.loan_source_base==lo&&d.loan_source_end==end&&!d.fill_bind_ready,
                 "loan changed or was withdrawn while genuinely held");
        }
        d.loan_ready=1;until([&]{return binds==1;},"loan did not accept with the actual external consumer");
        d.loan_ready=0;
        need(!d.loan_valid&&d.fill_lease_active,"accepted loan did not retain exact source allocation");
        d.span_run_valid=1;d.span_run_start_addr=hi;d.span_run_end_addr=end;
        d.span_run_tag=0x36;d.span_run_max_attempts=1;d.span_run_max_lane_cycles=900;d.span_run_gap_cycles=2;
        step(9);
        d.loan_release_valid=1;d.loan_release_epoch=epoch;
        until([&]{return release_checks==1&&!d.fill_lease_active;},"actual matching checked release did not clear selected allocation");
        step(4);
        need(release_takes==1&&!d.fill_source_write_paid&&!d.fill_source_b_paid&&!d.fill_lease_active,
             "exact release did not restore idle eligibility");
        d.fill_arm_valid=1;d.fill_arm_epoch=next_epoch;d.fill_arm_awid=bulk_id;
        until([&]{return armed==2&&d.fill_lease_active;},"strictly newer arm did not accept after actual release");
        need(d.fill_lease_epoch==next_epoch&&!d.loan_valid&&!d.fill_source_b_paid,
             "new exact arm inherited previous loan or B credit");
    }
    void cannot_lend() {
        phase="original upper no-op or media error settled B without a loan";
        d.fill_arm_valid=1;d.fill_arm_epoch=next_epoch;d.fill_arm_awid=bulk_id;
        d.fill_bind_valid=1;d.fill_bind_epoch=epoch;d.loan_ready=1;
        for(unsigned n=0;n<24;++n){
            step(1);
            need(d.fill_quarantined&&!d.fill_arm_ready&&!d.fill_bind_ready&&!d.loan_valid&&!d.fill_source_prepared&&
                 d.fill_lease_active&&d.fill_lease_epoch==epoch&&d.fill_source_b_paid&&
                 d.fill_status==(mode==UpperZero?no_write:media_error)&&hi_mem==encode(hi_init)&&lo_mem==encode(lo_write),
                 "actual incomplete protected fill granted a new loan or lost exact consumed status");
        }
    }
    void mounted() {
        phase="mount correct RS format";
        d.media_format_valid=1;d.media_format=rs_format;
        until([&]{return d.media_open;},"expected real format never mounted");
        if(mode==Mounted)positive();
        else {offer_arm();until([&]{return armed==1;},"protected phase never armed");}
        selected();
        if(mode==Mounted)loan();else cannot_lend();
        const bool good=mode==Mounted,failed=mode==UpperError;
        need(armed==(good?2u:1u)&&genuine_b==1&&binds==(good?1u:0u)&&release_checks==(good?1u:0u)&&lower_hold>=7&&
             upper_hold>=(mode==UpperZero?0u:9u)&&final_b_hold==8&&
             qualified_capture==(mode==UpperZero?1u:2u)&&exact_guard_returns==qualified_capture&&
             modes_write==(good?3u:failed?2u:1u)&&modes_read==(good?3u:0u)&&
             errors==(failed?1u:0u)&&scalar_b==(good?1u:0u),
             "end-to-end host/guard/native, paid count or independent scope lost");
        for(const auto& e:events)if(e.enabled)need(e.offered&&e.guard&&e.native&&e.token&&e.phy&&e.returned&&e.upstream,
                                                  "enabled actual physical ticket was abandoned");
        report(good?"mounted":failed?"upper_media_error":"upper_zero");
    }
    void wrong_first() {
        phase="rejected first format with real held AW/W/AR/arm offers";
        issue_aw(lo,1);offer_w(lo_write,full,false);offer_arm();
        d.s_arvalid=1;d.s_araddr=peer;d.s_arid=peer_id;
        d.media_format_valid=1;d.media_format=0;
        until([&]{return d.media_format_fault;},"wrong first declaration did not stick");
        step(63);
        need(format_count==1&&!armed&&host&&!host->aw&&!host->w&&d.s_awvalid&&d.s_wvalid&&
             d.s_arvalid&&d.fill_arm_valid&&!modes_read&&!modes_write&&!qualified_capture&&
             !binds&&!release_checks&&std::all_of(cold_refs.begin(),cold_refs.end(),[](auto n){return n>0;}),
             "cold rejection consumed real demand or all-lane refresh missing");
        report("wrong_first");
    }
    void report(const char* label) const {
        std::cout<<"PASS hbm3e_axi_banked_guarded_rs_span_u64_fill_burst_"<<label
                 <<" checks="<<checks<<" cycles="<<cycle<<" arms="<<armed
                 <<" captures="<<qualified_capture<<" guard_returns="<<exact_guard_returns
                 <<" selected_b="<<genuine_b<<" old_b_hold="<<old_b_hold<<" final_b_hold="<<final_b_hold
                 <<" lower_hold="<<lower_hold<<" upper_hold="<<upper_hold
                 <<" loans="<<binds<<" release_takes="<<release_takes<<" release_checks="<<release_checks
                 <<" scalar_b="<<scalar_b<<" phy_reads="<<modes_read<<" phy_writes="<<modes_write
                 <<" phy_errors="<<errors<<" ref0="<<cold_refs[0]<<" ref1="<<cold_refs[1]
                 <<" ref2="<<cold_refs[2]<<" ref3="<<cold_refs[3]<<"\n";
    }
public:
    explicit Bench(Mode m):mode(m) {}
    void run(){init();if(mode==WrongFirst)wrong_first();else mounted();d.final();}
};
}
int main(int argc,char** argv) {
    try {
        Mode mode=Mounted;
        if(argc>2)throw std::runtime_error("expected at most one run mode");
        if(argc==2){
            const std::string arg=argv[1];
            if(arg=="--upper-zero")mode=UpperZero;
            else if(arg=="--upper-media-error")mode=UpperError;
            else if(arg=="--wrong-first")mode=WrongFirst;
            else throw std::runtime_error("unknown fixture mode");
        }
        Verilated::commandArgs(argc,argv);
        Bench(mode).run();
        return 0;
    }catch(const std::exception& e){
        std::cerr<<"FAIL hbm3e_axi_banked_guarded_rs_span_u64_fill_burst "<<e.what()<<"\n";
        return 1;
    }
}

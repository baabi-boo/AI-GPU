#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive P93's integrated dual-AR fixture from exact P92 model/oracle bytes."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

SOURCE_SHA256 = "d5c973bcd6d1742d92534af9d9cee0104f891e6e130647685953324788dd1ec5"
OUTPUT_SHA256 = "619e5a2fc9bd68c00dc865643b3dae1a39abbe4cfa2b0449c264054765635d40"
OUTPUT_NAME = "tb_hbm3e_axi_banked_guarded_rs_span_read_pair_top.cpp"


def region(t: str, beg: str, end: str) -> str:
    if t.count(beg) != 1 or t.count(end) != 1:
        raise ValueError(f"unexpected P92 section {beg!r} .. {end!r}")
    first, last = t.index(beg), t.index(end)
    if first >= last:
        raise ValueError(f"reversed P92 section {beg!r} .. {end!r}")
    return t[first:last]


def swap(t: str, old: str, new: str) -> str:
    if t.count(old) != 1:
        raise ValueError(f"unexpected P92 fixture splice: {old.splitlines()[0]!r}")
    return t.replace(old, new)


GEOMETRY = """constexpr unsigned lanes=4, readers=2, writer=0, first_reader=1, first_patrol=3, guard_clients=7;
constexpr unsigned okay=0, slverr=2, read=0, write=1, scrub=2, rs_format=1;
constexpr unsigned span_tag=0x6b,span_cap=1,span_lane_cycles=1200,span_gap=2,span_mask=1;
constexpr Addr span_start=0x90006000ULL,span_end=span_start+64;
constexpr Addr bad_start=0xffffffc0ULL,bad_end=0x100000040ULL;
constexpr std::uint64_t patch_mask=0x8140002080030201ULL;
enum Image { S, A0, A1, B0, B1, C0, D0, Y, Images };
constexpr std::array<Addr,Images> address{
    span_start,0x80004000ULL,0x80004040ULL,0x80004480ULL,0x800044c0ULL,
    0x90005080ULL,0x900054c0ULL,0xa21364c0ULL
};
constexpr unsigned lane(Image i) {return unsigned((address[i]>>6)&3);}
constexpr unsigned local(Image i) {return unsigned(address[i]>>8);}
constexpr unsigned lane_addr(Image i) {return local(i)*64;}
constexpr bool bit(std::uint64_t m,unsigned i) {return (m>>i)&1;}
static_assert(lane(S)==0 && lane(A0)==0 && lane(A1)==1 && lane(B0)==2 && lane(B1)==3 &&
              lane(C0)==2 && lane(D0)==3 && lane(Y)==3);
static_assert(address[A1]==address[A0]+64 && address[B1]==address[B0]+64 &&
              lane_addr(S)==0x24001800 && (bad_start>>6)+2==(bad_end>>6) && bad_end>(1ULL<<32));
static_assert(local(S)!=local(A0) && local(B0)!=local(C0) &&
              local(B1)!=local(D0) && local(B1)!=local(Y) && local(D0)!=local(Y));
static_assert(patch_mask && patch_mask!=~std::uint64_t(0) && !bit(patch_mask,34) && !bit(patch_mask,51));
enum RDJob { Older, Younger, Third, ReuseID, Reads };
enum WRJob { Patch, Writes };
enum Event { SRead, AFirst, ALast, BFirst, BLast, CRead, DRead, YOld, YWR, Events };
struct Media {Image image; bool wr, corrected, error;};
constexpr std::array<Media,Events> media{{
    {S,false,false,false},{A0,false,false,false},{A1,false,false,false},
    {B0,false,false,false},{B1,false,false,false},{C0,false,false,false},{D0,false,false,true},
    {Y,false,true,false},{Y,true,false,false}
}};
struct ReadTx {Image first; unsigned id,count; std::array<Event,2> cas;};
constexpr std::array<ReadTx,Reads> rtx{{
    {A0,0x43,2,{AFirst,ALast}},{B0,0x9a,2,{BFirst,BLast}},
    {C0,0x27,1,{CRead,Events}},{D0,0x43,1,{DRead,Events}}
}};
struct WriteTx {Addr addr; unsigned id,count,status;};
constexpr std::array<WriteTx,Writes> wtx{{{address[Y],0x35,1,okay}}};
constexpr std::array<std::array<Event,4>,lanes> lane_order{{
    {SRead,AFirst,Events,Events},{ALast,Events,Events,Events},
    {BFirst,CRead,Events,Events},{BLast,YOld,YWR,DRead}
}};
constexpr std::array<unsigned,lanes> lane_len{2,1,2,4};
enum Command : unsigned { Act, Pre, Rd, Wr, Ref };

"""

TOP_TYPES = """struct RHead {
    unsigned slot,id,status;
    bool last;
    Beat data;
    bool operator==(const RHead& h) const {
        return slot==h.slot && id==h.id && status==h.status && last==h.last && data==h.data;
    }
};
struct ReadState {
    std::optional<unsigned> slot;
    std::array<Ticket,2> ticket{};
    unsigned issued=0,returned=0;
    bool done=false;
};
"""

CORE = """class Bench {
    Vtb_hbm3e_axi_banked_guarded_rs_span_read_pair_top d;
    const bool wrong_case;
    std::array<Beat,Images> payload{};
    std::array<Code,Images> clean{},backing{},initial{};
    Beat patch{},merged{};
    Code merged_code{};
    std::array<ReadState,Reads> rs{};
    std::array<WriteState,Writes> ws{};
    std::array<std::optional<RDJob>,readers> active{};
    std::optional<RDJob> ar_offer;
    std::optional<WRJob> aw_offer,active_w;
    std::optional<RHead> held_r;
    bool held_b=false;
    unsigned prefer=0;
    std::array<std::optional<Flight>,lanes> live{};
    std::array<std::array<std::optional<unsigned>,8>,lanes> rows{};
    std::array<unsigned,lanes> cursor{},closed_refs{};
    std::array<bool,Events> cas{},phy_paid{},terminal{};
    struct SpanState {
        bool offered=false,active=false,paid=false,launched=false,received=false,reserved=false,scrub_paid=false;
        std::optional<unsigned> escrow_tag,guard_tag;
        unsigned escrow_cycle=0,child_cycle=0;
        RawReceipt child{};
        std::optional<OuterReceipt> held;
    } span;
    bool release_a0=false,release_a1=false,release_b1=false,release_y=false;
    unsigned cycle=0,checks=0,format_count=0,format_cycle=0,cold_span_hold=0;
    unsigned ar_total=0,r_total=0,aw_total=0,w_total=0,b_total=0;
    unsigned lower_r=0,lower_w=0,guard_admits=0,native_terms=0,rd=0,wr=0,phy_terms=0;
    unsigned span_admits=0,span_results=0,child_launches=0,child_results=0,scrub_escrows=0,scrub_terms=0;
    unsigned span_hold=0,held_span_ar=0,held_span_r=0,held_span_b=0;
    unsigned full_ar_hold=0,duplicate_hold=0,capacity_final_edge=0,duplicate_final_edge=0;
    unsigned stable_contender=0,equal_tag_paid=0,younger_r_before_old_phy=0,b_during_old_last=0;
    unsigned ue_r=0,rmw_correction=0,held_y=0;
    const char* phase="reset";

"""

HELPERS = """    unsigned owned() const {
        return unsigned(active[0].has_value()) | (unsigned(active[1].has_value())<<1);
    }
    static Event read_event(RDJob j,unsigned i) {return rtx[j].cas[i];}
    static Event write_event(WRJob) {return YWR;}
    const Beat& value(Event x) const {return x==YWR?merged:payload[media[x].image];}
    const Code& write_code() const {return merged_code;}
    const Beat& wdata(WRJob) const {return patch;}
    static std::uint64_t strobe(WRJob) {return patch_mask;}
    bool span_blocked() const {return d.span_rsp_valid&&!d.span_rsp_ready;}
    bool old_pair_owed() const {return owed(AFirst)&&!release_a0&&owed(ALast)&&!release_a1;}
    bool old_last_owed() const {return owed(ALast)&&!release_a1;}
    static bool onehot0(unsigned x) {return (x&(x-1))==0;}
    void seed() {
        Beat known{};
        for(unsigned i=0;i<known.size();++i)known[i]=Byte(i);
        const std::array<Byte,8> parity{0xa9,0xdc,0x83,0xc2,0x20,0x87,0x5d,0x8b};
        const auto anchor=encode(known);
        need(std::equal(parity.begin(),parity.end(),anchor.begin()+64),"independent RS1 parity orientation changed");
        for(unsigned i=0;i<Images;++i){
            payload[i]=pattern(0x17+19*i);clean[i]=encode(payload[i]);backing[i]=clean[i];
            for(unsigned j=0;j<i;++j)need(clean[i]!=clean[j]&&address[i]!=address[j],"two physical backings alias");
        }
        backing[Y][34]^=0x81;backing[Y][51]^=0x2d;
        backing[D0][0]^=4;backing[D0][10]^=1;
        initial=backing;
        for(unsigned i=0;i<64;++i){
            patch[i]=payload[Y][i]^Byte(1+(19*i)%255);
            merged[i]=bit(patch_mask,i)?patch[i]:payload[Y][i];
            need((merged[i]!=payload[Y][i])==bit(patch_mask,i),"weak corrected-old WSTRB oracle");
        }
        merged_code=encode(merged);
        need(backing[Y]!=clean[Y]&&backing[D0]!=clean[D0]&&merged_code!=backing[Y],
             "correctable old data or modeled UE did not introduce observable damage");
    }
"""

R_CONTROL = """    void take_R(RDJob j) {
        const auto &s=rs[j];
        need(s.slot&&active[*s.slot]==j&&!s.done,"fixture cannot pay R without a live owned reader");
        const unsigned before=s.returned;
        until([&]{return d.s_rvalid;},"missing actual public R beat");
        need(d.reader_r_sel==*s.slot&&d.s_rid==rtx[j].id,"unexpected inter-burst order under controlled host pacing");
        d.s_rready=1;tick();d.s_rready=0;
        need(s.returned==before+1,"public RREADY did not consume one real selected leaf beat");
    }
"""

FRONTIER = """    RHead expect_head(unsigned slot) {
        need(slot<readers&&active[slot],"R head has no real reader owner");
        const auto j=*active[slot]; const auto &s=rs[j]; const auto &t=rtx[j];
        const auto i=s.returned;
        need(i<t.count&&s.ticket[i].guard&&s.ticket[i].paid&&terminal[read_event(j,i)],
             "a leaf exposed R before the exact ordered real guard result");
        const auto x=read_event(j,i);
        return {slot,t.id,media[x].error?slverr:okay,i+1==t.count,media[x].error?Beat{}:value(x)};
    }
    void check_frontier() {
        const unsigned mask=owned(), acq=d.reader_ar_take, rel=d.reader_owner_release, rt=d.reader_r_take;
        need(d.reader_owned==mask && d.reader_r_eligible==(d.reader_r_offer&mask)&&
             onehot0(acq)&&onehot0(rt)&&onehot0(d.reader_ar_offer)&&
             acq==d.reader_owner_acquire&&acq==(d.reader_ar_offer&d.reader_ar_ready)&&
             rel==(rt&d.reader_rlast)&&rt==(d.reader_r_offer&d.reader_r_ready)&&
             !(acq&mask)&&!(acq&rel),
             "real owner, leaf AR/R handshakes or same-edge ownership recycling diverged");
        need(bool(d.pair_ar_offer)==bool(d.media_open&&d.s_arvalid)&&
             bool(d.pair_ar_take)==bool(d.s_arvalid&&d.s_arready)&&bool(acq)==bool(d.pair_ar_take)&&
             (!acq||acq==(1u<<d.reader_ar_sel))&&bool(rt)==bool(d.s_rvalid&&d.s_rready)&&
             d.reader_r_ready==rt&&(!rt||rt==(1u<<d.reader_r_sel)),
             "public admission/consumption did not match the real selected P74 leaf");
        need(d.reader_r_prefer==prefer&&bool(d.reader_r_hold)==bool(held_r)&&
             (!held_r||d.reader_r_held_sel==held_r->slot),
             "arbiter advanced preference without paid R or lost its actual held source");
        if(mask) need(!d.axi_read_drained,"read pair reported drain while a host ID still owned an engine");
        for(unsigned slot=0;slot<readers;++slot) {
            if(active[slot]) {
                need(d.reader_owner_id[slot]==rtx[*active[slot]].id&&!bit(d.reader_ar_ready,slot),
                     "real live reader lost its AXI owner ID or opened a second private AR");
            }
            if(bit(d.reader_r_offer,slot)) {
                const RHead leaf{slot,d.reader_rid[slot],d.reader_rresp[slot],bit(d.reader_rlast,slot),
                                 unpack<64>(d.reader_rdata[slot])};
                need(leaf==expect_head(slot),"private P74 offered a foreign head/payload/status");
            }
        }
        if(held_r)need(d.s_rvalid,"stalled public RVALID was withdrawn");
        if(ar_offer==Third&&!rs[Younger].done) {
            need(mask==3&&!d.s_arready&&!acq&&!d.reader_ar_offer,
                 "distinct third AR was privately admitted while both unretired slots were still owned");
            ++full_ar_hold;
        }
        if(ar_offer==ReuseID&&!rs[Older].done) {
            need(rs[Older].slot&&mask==(1u<<*rs[Older].slot)&&
                 bit(d.reader_ar_ready,1-*rs[Older].slot)&&!d.s_arready&&!acq&&!d.reader_ar_offer,
                 "same-ID AR escaped while its old host ID still owns a slot and the other leaf is truly free");
            ++duplicate_hold;
        }
    }
    void check_results() {
        if(d.s_rvalid) {
            const unsigned slot=d.reader_r_sel;
            const RHead actual{slot,d.s_rid,d.s_rresp,bool(d.s_rlast),unpack<64>(d.s_rdata)};
            need(bit(d.reader_r_eligible,slot)&&actual==expect_head(slot)&&
                 (!held_r||*held_r==actual),"public selected R source, tuple, status or independent held head changed");
            const auto j=*active[slot];
            auto &s=rs[j];
            if(!d.s_rready&&held_r&&j==Younger&&s.returned==1&&d.reader_r_eligible==3) {
                need(rs[Older].slot&&prefer==*rs[Older].slot&&prefer!=slot&&terminal[AFirst],
                     "two-source stall did not exercise a real eligible preferred contender");
                ++stable_contender;
            }
            if(!d.s_rready) {held_r=actual;}
            else {
                if(j==Younger&&s.returned==0) {
                    need(old_pair_owed()&&!phy_paid[AFirst]&&ar_offer==Third&&!d.s_arready,
                         "younger nonlast host R did not really pay before older PHY, with third AR blocked");
                    ++younger_r_before_old_phy;
                }
                if(j==Younger&&actual.last&&ar_offer==Third) {
                    need(!d.pair_ar_take&&owned()==3,"distinct third AR recycled the older state on the B RLAST edge");
                    ++capacity_final_edge;
                }
                if(j==Older&&actual.last&&ar_offer==ReuseID) {
                    need(!d.pair_ar_take&&bit(d.reader_ar_ready,1-slot),"same-ID AR accepted on the old actual RLAST edge");
                    ++duplicate_final_edge;
                }
                if(j==ReuseID){
                    need(actual.status==slverr&&actual.data==Beat{}&&terminal[DRead]&&!bit(d.phy_cpl_error,lane(D0)),
                         "new same-ID UE R did not come from real corrupted codeword and zero typed terminal");
                    ++ue_r;
                }
                if(span_blocked())++held_span_r;
                ++s.returned;++r_total;prefer=1-slot;held_r.reset();
                if(actual.last){active[slot].reset();s.done=true;}
            }
        }
        if(held_b)need(d.s_bvalid,"held B was withdrawn");
        held_b=d.s_bvalid&&!d.s_bready;
        if(d.s_bvalid) {
            need(active_w&&d.s_bid==wtx[*active_w].id&&d.s_bresp==okay&&
                 ws[*active_w].w_paid==1&&ws[*active_w].ticket.paid&&terminal[YWR]&&phy_paid[YWR],
                 "B preceded its exact guarded masked WRITE or lost its identity/status");
            if(d.s_bready) {
                need(old_last_owed()&&ar_offer==ReuseID,"independent B did not pay during a real older last-beat PHY debt");
                if(span_blocked())++held_span_b;
                ++b_total;++b_during_old_last;ws[*active_w].b_paid=true;active_w.reset();
            }
        }
    }

"""

ADAPTER = """    void check_adapter() {
        const bool corrected_write=bit(d.bridge_rsp_fire,writer)&&d.bridge_rsp_op[writer]==write
                                  &&bit(d.bridge_rsp_corrected,writer)&&!bit(d.bridge_rsp_error,writer);
        need(bool(d.axi_rmw_corrected_pulse)==corrected_write,
             "masked RMW correction was not the actual accepted lower WRITE terminal");
        if(d.axi_rmw_corrected_pulse)++rmw_correction;
        for(unsigned slot=0;slot<readers;++slot) {
            const unsigned c=first_reader+slot;
            if(bit(d.bridge_req_valid,c)) {
                need(active[slot].has_value(),"unowned reader offered a native demand");
                const auto j=*active[slot];auto &s=rs[j]; const auto &t=rtx[j];
                need(s.issued<t.count&&s.issued-s.returned<2&&d.bridge_req_op[c]==read&&
                     d.bridge_req_beat[c]==(address[t.first]>>6)+s.issued&&d.bridge_req_strobe[c]==0&&
                     unpack<64>(d.bridge_req_data[c])==Beat{},
                     "reader lost its own two-credit shape, native beat, zero payload or opcode");
                if(bit(d.bridge_req_fire,c)) {
                    auto &ticket=s.ticket[s.issued];
                    ticket.tag=unsigned(d.bridge_req_tag[c]);
                    for(unsigned i=s.returned;i<s.issued;++i)
                        need(ticket.tag!=s.ticket[i].tag,"one real lower client aliased two live local tags");
                    ++s.issued;++lower_r;
                }
            }
            if(bit(d.bridge_rsp_fire,c)) {
                need(active[slot].has_value(),"guard paid to an unowned P74 client");
                const auto j=*active[slot];auto &s=rs[j];
                unsigned i=s.returned;
                while(i<s.issued&&s.ticket[i].tag!=unsigned(d.bridge_rsp_tag[c]))++i;
                need(i<s.issued&&s.ticket[i].guard&&!s.ticket[i].paid,"foreign or repeated lower tag for the real read client");
                const auto x=read_event(j,i);
                need(terminal[x]&&phy_paid[x]&&d.bridge_rsp_op[c]==read&&!bit(d.bridge_rsp_corrected,c)&&
                     bit(d.bridge_rsp_error,c)==media[x].error&&
                     unpack<64>(d.bridge_rsp_data[c])==(media[x].error?Beat{}:value(x)),
                     "read result had wrong client/tag, real terminal timing, typed error or independent payload");
                if(x==BFirst) {
                    const auto &a=rs[Older].ticket[0];const auto &b=s.ticket[0];
                    need(old_pair_owed()&&a.guard&&!a.paid&&a.tag==0u&&b.tag==a.tag&&
                         rs[Older].slot&&*rs[Older].slot!=slot,
                         "actual equal local tag 0 was not concurrently owned by separate guard clients");
                    ++equal_tag_paid;
                }
                s.ticket[i].paid=true;
            }
        }
        if(bit(d.bridge_req_valid,writer)) {
            need(active_w.has_value(),"unowned writer emitted a native demand offer");
            auto &s=ws[*active_w];
            need(s.w_paid==1&&!s.ticket.tag&&d.bridge_req_op[writer]==write&&
                 d.bridge_req_beat[writer]==(wtx[*active_w].addr>>6)&&d.bridge_req_strobe[writer]==strobe(*active_w)&&
                 unpack<64>(d.bridge_req_data[writer])==wdata(*active_w),
                 "writer offer lost WSTRB, WDATA, address or active AW/W owner");
            if(bit(d.bridge_req_fire,writer)){s.ticket.tag=unsigned(d.bridge_req_tag[writer]);++lower_w;}
        }
        if(bit(d.bridge_rsp_fire,writer)) {
            need(active_w.has_value(),"guard paid an unowned write");
            auto& s=ws[*active_w];
            need(s.ticket.tag==unsigned(d.bridge_rsp_tag[writer])&&s.ticket.guard&&!s.ticket.paid&&terminal[YWR]&&
                 d.bridge_rsp_op[writer]==write&&!bit(d.bridge_rsp_error,writer)&&bit(d.bridge_rsp_corrected,writer)&&
                 unpack<64>(d.bridge_rsp_data[writer])==Beat{},
                 "exact guarded write terminal lost owner, zero payload or corrected old-data flag");
            s.ticket.paid=true;
        }
    }

    void check_admissions() {
        for(unsigned l=0;l<lanes;++l) {
            const unsigned mask=d.lane_guard_fire[l];
            need(onehot0(mask),"multiple admissions on one actual lane guard edge");
            for(unsigned c=0;c<guard_clients;++c)if(bit(mask,c)) {
                const unsigned b=d.lane_guard_beat[l][c],op=d.lane_guard_op[l][c],tag=d.lane_guard_tag[l][c];
                if(c>=first_reader&&c<first_patrol) {
                    const unsigned slot=c-first_reader;
                    need(active[slot].has_value(),"lane accepted an unsolicited dedicated reader");
                    const auto j=*active[slot];auto &s=rs[j];
                    unsigned i=s.returned;
                    while(i<s.issued&&s.ticket[i].tag!=tag)++i;
                    need(i<s.issued&&!s.ticket[i].guard&&op==read,"actual lane admission did not match one owed client and local tag");
                    const auto im=media[read_event(j,i)].image;
                    need(l==lane(im)&&b==local(im),"actual read guard striped to the wrong beat");
                    s.ticket[i].guard=true;
                } else if(c==writer) {
                    need(active_w.has_value(),"lane accepted an unsolicited writer");
                    auto &s=ws[*active_w];
                    need(s.ticket.tag==tag&&!s.ticket.guard&&op==write&&l==lane(Y)&&b==local(Y),
                         "actual guard lost captured write tag or stripe");
                    s.ticket.guard=true;
                } else {
                    need(span.active&&span.launched&&span.reserved&&l==lane(S)&&c==first_patrol+l&&
                         span.escrow_tag==tag&&!span.guard_tag&&span.escrow_cycle<cycle&&op==scrub&&b==local(S),
                         "SCRUB actual guard ingress lost uniquely owned span/tag/stripe or escrow edge");
                    span.guard_tag=tag;
                }
                ++guard_admits;
            }
        }
    }
    bool guard_owns(Event x) const {
        switch(x) {
            case SRead: return span.guard_tag.has_value();
            case AFirst: return rs[Older].ticket[0].guard;
            case ALast: return rs[Older].ticket[1].guard;
            case BFirst: return rs[Younger].ticket[0].guard&&old_pair_owed();
            case BLast: return rs[Younger].ticket[1].guard;
            case CRead: return rs[Third].ticket[0].guard&&rs[Younger].done&&!rs[Older].done;
            case DRead: return rs[ReuseID].ticket[0].guard&&rs[Older].done&&rs[Third].done&&ws[Patch].b_paid;
            case YOld: return ws[Patch].ticket.guard&&old_last_owed();
            case YWR: return ws[Patch].ticket.guard&&terminal[YOld]&&old_last_owed();
            default: return false;
        }
    }
"""

PHY_DRIVE = """    void drive_phy() {
        d.phy_cmd_ready=15;d.phy_cpl_valid=d.phy_cpl_error=d.phy_cpl_write=0;
        for(unsigned l=0;l<lanes;++l) {
            if(!live[l]||!live[l]->token||live[l]->phy_paid||cycle<live[l]->due)continue;
            const auto &f=*live[l];const auto x=f.kind;
            if((x==AFirst&&!release_a0)||(x==ALast&&!release_a1)||(x==BLast&&!release_b1)||(x==YWR&&!release_y))continue;
            d.phy_cpl_valid|=1u<<l;d.phy_cpl_token[l]=*f.token;
            if(media[x].wr)d.phy_cpl_write|=1u<<l;
            pack(d.phy_cpl_rcode[l],media[x].wr?Code{}:f.bytes);
        }
    }
"""

SPAN = """    void check_span_receipt() {
        if(span.held)need(d.span_rsp_valid,"backpressured span result was withdrawn");
        if(!span.active) {
            need(!d.span_busy&&!d.span_rsp_valid,"unowned span busy or output");
            return;
        }
        need(d.span_busy&&!d.span_run_ready&&d.span_rsp_launch_mask==(span.launched?span_mask:0)&&
             d.span_rsp_receipt_mask==(span.received?span_mask:0),"span ownership or actual child receipt mask changed");
        if(!span.received)need(!d.span_rsp_valid,"span returned before its true child receipt");
        if(!d.span_rsp_valid)return;
        const OuterReceipt raw{
            d.span_rsp_tag,d.span_rsp_status,d.span_rsp_start_addr,d.span_rsp_end_addr,d.span_rsp_plan_end_addr,
            d.span_rsp_target_mask,d.span_rsp_launch_mask,d.span_rsp_receipt_mask,
            d.span_rsp_total_attempted,d.span_rsp_total_clean,d.span_rsp_total_repaired,
            {projected_lane(0),projected_lane(1),projected_lane(2),projected_lane(3)}
        };
        need(!span.paid&&span.received&&span.launched&&span.child_cycle<cycle&&terminal[SRead]&&
             raw.tag==span_tag&&raw.status==0&&raw.start==span_start&&raw.end==span_end&&raw.plan_end==span_end&&
             raw.target==span_mask&&raw.launch==span_mask&&raw.received==span_mask&&
             raw.attempted==1&&raw.clean==1&&raw.repaired==0&&
             raw.lane==std::array<RawReceipt,lanes>{span.child,RawReceipt{},RawReceipt{},RawReceipt{}},
             "span lost exact one-beat raw child and aggregate accounting");
        if(span.held)need(raw==*span.held,"joined receipt changed while an independent live AXI request or result paid");
        if(d.span_rsp_ready) {
            need(span.held&&d.axi_read_drained&&!owned()&&held_span_ar==4&&held_span_r==6&&held_span_b==1,
                 "separate span sink paid before all required independent actual AXI handshakes");
            span.active=false;span.paid=true;span.held.reset();++span_results;
        } else {span.held=raw;++span_hold;}
    }

    void check_span_path() {
        need((d.child_run_valid&~span_mask)==0&&(d.child_run_fire&~d.child_run_valid)==0&&
             (d.patrol_reserve_fire&~span_mask)==0&&(d.scrub_req_valid&~span_mask)==0&&
             (d.scrub_rsp_valid&~span_mask)==0&&(d.scrub_rsp_fire&~d.scrub_rsp_valid)==0&&
             (d.child_rsp_valid&~span_mask)==0&&d.child_rsp_fire==d.child_rsp_valid,
             "span guarded activity reached a lane outside the actual single-beat plan");
        constexpr unsigned l=lane(S);
        if(bit(d.child_run_valid,l)) {
            need(span.active&&!span.launched&&d.child_run_tag[l]==span_tag&&
                 d.child_run_start[l]==lane_addr(S)&&d.child_run_end[l]==lane_addr(S)+64&&d.child_run_cap[l]==span_cap&&
                 d.child_run_cycles[l]==span_lane_cycles&&d.child_run_gap[l]==span_gap,
                 "real child launch lost its admitted span and exact local plan");
            if(bit(d.child_run_fire,l)){span.launched=true;++child_launches;}
        }
        if(bit(d.patrol_reserve_fire,l)) {
            need(span.active&&span.launched&&!span.reserved,"unowned SCRUB reservation");
            span.reserved=true;
        }
        if(bit(d.scrub_req_valid,l)) {
            need(span.active&&span.reserved&&!span.escrow_tag&&d.scrub_req_op[l]==scrub&&
                 d.scrub_req_beat[l]==(address[S]>>6)&&bit(d.scrub_req_zero,l),
                 "real single-beat SCRUB lost booked owner or full aperture beat");
            if(bit(d.scrub_req_ready,l)){
                span.escrow_tag=unsigned(d.scrub_req_tag[l]);span.escrow_cycle=cycle;++scrub_escrows;
            }
        }
        if(bit(d.scrub_rsp_valid,l)) {
            need(span.active&&span.guard_tag==unsigned(d.scrub_rsp_tag[l])&&!span.scrub_paid&&terminal[SRead]&&phy_paid[SRead]&&
                 d.scrub_rsp_op[l]==scrub&&bit(d.scrub_rsp_zero,l)&&!bit(d.scrub_rsp_corrected,l)&&!bit(d.scrub_rsp_error,l),
                 "clean SCRUB result did not settle exact actual lower lane/read owner");
            if(bit(d.scrub_rsp_fire,l)){span.scrub_paid=true;++scrub_terms;}
        }
        if(bit(d.child_rsp_fire,l)) {
            const auto raw=raw_child(l);
            const RawReceipt expected{0,lane_addr(S)+64,1,1,0,false,0,0,raw.elapsed};
            need(span.active&&span.launched&&!span.received&&span.scrub_paid&&d.child_rsp_tag[l]==span_tag&&
                 raw.elapsed>0&&raw.elapsed<span_lane_cycles&&raw==expected,"raw child did not follow its own paid typed work");
            span.received=true;span.child=raw;span.child_cycle=cycle;++child_results;
        }
    }

"""

HOST_AR = """        if(d.s_arvalid) {
            need(ar_offer.has_value(),"unowned public AR offer");
            const auto j=*ar_offer;const auto &t=rtx[j];auto &s=rs[j];
            need(d.s_araddr==address[t.first]&&d.s_arid==t.id&&unsigned(d.s_arlen)+1==t.count&&
                 d.s_arsize==6&&d.s_arburst==1&&!d.s_arlock,"held public AR tuple mutated");
            if(d.pair_ar_take) {
                const unsigned slot=d.reader_ar_sel;
                need(slot<readers&&!active[slot]&&!s.slot&&d.reader_ar_take==(1u<<slot)&&
                     bit(d.reader_ar_ready,slot)&&!bit(d.reader_owned,slot)&&span_blocked()&&!wrong_case,
                     "new AR did not enter one actual pre-existing free leaf during the held span");
                if(j==Younger)need(old_pair_owed()&&rs[Older].slot&&*rs[Older].slot!=slot,
                                   "younger distinct ID did not get its independent reader during older PHY debt");
                if(j==Third)need(rs[Younger].slot==slot&&rs[Younger].done&&!rs[Older].done&&old_last_owed(),
                                 "distinct third did not take the actual freed younger slot while older remained live");
                if(j==ReuseID)need(rs[Older].done&&rs[Third].done&&duplicate_final_edge==1,
                                   "same-ID successor was reacquired outside a later edge after old actual RLAST");
                active[slot]=j;s.slot=slot;ar_offer.reset();++ar_total;++held_span_ar;
            }
        }
"""

TICK = """    void tick() {
        need(cycle<5000,"bounded dual-AR RS witness exhausted");
        d.clk=0;drive_phy();d.eval();
        need(!d.refresh_overdue&&!d.phy_protocol_fault&&!d.guard_protocol_fault&&!d.lane_guard_protocol_fault&&
             !d.router_protocol_fault&&!d.span_protocol_fault&&!d.patrol_protocol_fault&&!d.axi_write_protocol_fault&&
             !d.axi_read_protocol_fault&&!d.axi_read_corrected_pulse,
             "reader, writer, patrol or real transport raised an unexpected diagnostic");
        check_format();
        need(bool(d.writer_aw_offer)==bool(d.media_open&&d.s_awvalid)&&
             bool(d.writer_w_offer)==bool(d.media_open&&d.s_wvalid)&&
             bool(d.writer_aw_take)==bool(d.s_awvalid&&d.s_awready)&&
             bool(d.writer_w_take)==bool(d.s_wvalid&&d.s_wready),
             "front-end writer format fence disagreed with actual leaf acceptance");
        check_frontier();
        if(owed(AFirst)&&!release_a0)need(!bit(d.phy_cpl_valid,lane(A0))&&!terminal[AFirst],"held older first PHY paid early");
        if(owed(ALast)&&!release_a1)need(!bit(d.phy_cpl_valid,lane(A1))&&!terminal[ALast],"held older final PHY paid early");
        if(owed(BLast)&&!release_b1)need(!bit(d.phy_cpl_valid,lane(B1))&&!terminal[BLast],"held younger final PHY paid early");
        if(owed(YWR)&&!release_y) {
            need(!d.s_bvalid&&backing[Y]==initial[Y]&&old_last_owed(),"B/model storage escaped an actually held WRITE");
            ++held_y;
        }
        check_span_receipt();
        check_results();check_adapter();check_admissions();check_native();check_phy();check_span_path();
        const bool clear_ar=d.pair_ar_take,clear_aw=d.writer_aw_take,clear_span=d.span_take,clear_format=d.format_take;
        check_host_requests();check_span_request();
        d.clk=1;d.eval();++cycle;
        d.clk=0;
        if(clear_ar)d.s_arvalid=0;
        if(clear_aw)d.s_awvalid=0;
        if(clear_span)d.span_run_valid=0;
        if(clear_format)d.media_format_valid=0;
        d.eval();
    }
"""

WRONG = """    void wrong_mount() {
        phase="wrong first format, actual held AW/W/AR and malformed global span";
        launch(Older);early_w();offer_span();
        aw_offer=Patch;d.s_awvalid=1;d.s_awaddr=wtx[Patch].addr;d.s_awid=wtx[Patch].id;d.s_awlen=0;
        d.s_bready=1;d.s_rready=1;d.span_rsp_ready=1;
        for(unsigned n=0;n<8;++n)tick();
        d.media_format=0;d.media_format_valid=1;
        until([&]{return d.media_format_fault;},"wrong first format never reached its actual sticky fault");
        d.media_format=rs_format;d.media_format_valid=1;
        until([&]{return closed_refs[0]&&closed_refs[1]&&closed_refs[2]&&closed_refs[3];},
              "wrong mount blocked one of four actual REF commands");
        for(unsigned n=0;n<8;++n)tick();
        need(format_count==1&&d.media_format_fault&&!d.media_format_ready&&!d.media_open&&
             d.media_format_valid&&d.media_format==rs_format&&d.s_awvalid&&d.s_wvalid&&d.s_arvalid&&
             d.s_awaddr==wtx[Patch].addr&&d.s_awid==wtx[Patch].id&&d.s_awlen==0&&d.s_wlast&&
             d.s_wstrb==patch_mask&&unpack<64>(d.s_wdata)==patch&&
             d.s_araddr==address[rtx[Older].first]&&d.s_arid==rtx[Older].id&&d.s_arlen==1&&
             d.span_run_valid&&d.span_run_tag==span_tag&&d.span_run_start_addr==bad_start&&d.span_run_end_addr==bad_end&&
             cold_span_hold>=17&&span.offered&&!span.active&&!span.paid&&!owned()&&!ar_total&&!r_total&&
             !aw_total&&!w_total&&!b_total&&!span_admits&&!span_results&&!child_launches&&!child_results&&
             !scrub_escrows&&!scrub_terms&&aw_offer==Patch&&ar_offer==Older&&
             !lower_w&&!lower_r&&!guard_admits&&!rd&&!wr&&!native_terms&&!phy_terms&&initial==backing,
             "wrong mount captured hidden reader/writer/span work, fabricated an output or changed modeled storage");
        std::cout<<"PASS hbm3e_axi_banked_guarded_rs_span_read_pair_wrong_first checks="<<checks<<" cycles="<<cycle
                 <<" format_accepts="<<format_count<<" format_fault="<<unsigned(d.media_format_fault)
                 <<" aw="<<aw_total<<" w="<<w_total<<" ar="<<ar_total<<" b="<<b_total<<" r="<<r_total
                 <<" span_takes="<<span_admits<<" span_results="<<span_results<<" held_malformed="<<cold_span_hold
                 <<" lane_admits="<<guard_admits<<" phy_reads="<<rd<<" phy_writes="<<wr
                 <<" closed_ref0="<<closed_refs[0]<<" closed_ref1="<<closed_refs[1]
                 <<" closed_ref2="<<closed_refs[2]<<" closed_ref3="<<closed_refs[3]<<'\\n';
        // All five undelivered producer offers remain asserted and unchanged.
    }
"""

MOUNTED = """    void mounted() {
        phase="registered RS1 mount and genuine independent span result held";
        offer_span();
        for(unsigned n=0;n<8;++n)tick();
        d.media_format=rs_format;d.media_format_valid=1;
        until([&]{return d.media_open;},"valid RS1 declaration did not open its registered mount");
        until([&]{return d.span_rsp_valid;},"clean trusted span did not yield an actual joined receipt");
        need(span.active&&span.received&&terminal[SRead]&&phy_paid[SRead]&&cold_span_hold==9,
             "clean span was not owned independently of later AXI admissions");
        phase="A both PHY tokens held; B buys second reader and pays nonfinal first";
        launch(Older);
        until([&]{return old_pair_owed();},"older two real lane PHY READ tokens were not both withheld");
        launch(Younger);
        until([&]{return rs[Younger].slot&&rs[Younger].ticket[0].paid&&owed(BLast);},
              "younger lower result and actual held last CAS did not materialize independently");
        launch(Third);
        for(unsigned n=0;n<7;++n)tick();
        take_R(Younger);
        need(rs[Younger].slot&&active[*rs[Younger].slot]==Younger&&rs[Younger].returned==1&&!rs[Younger].done&&
             old_pair_owed()&&ar_offer==Third&&owned()==3&&equal_tag_paid==1&&younger_r_before_old_phy==1&&
             rs[Older].slot&&d.reader_r_prefer==*rs[Older].slot,
             "younger nonlast R did not rotate preference and retain its real owner/third-AR block");

        phase="B1 pinned; release competing preferred A0 only after a sampled stall";
        release_b1=true;
        until([&]{return d.s_rvalid;},"younger last real R never became the held public head");
        tick();
        need(held_r&&held_r->slot==*rs[Younger].slot&&held_r->last&&d.reader_r_hold&&
             d.reader_r_eligible==(1u<<*rs[Younger].slot)&&old_pair_owed(),
             "B1 was not actually pinned alone prior to making its preferred contender eligible");
        release_a0=true;
        until([&]{return d.reader_r_eligible==3;},"older actual memory return did not expose its distinct real R head");
        for(unsigned n=0;n<11;++n)tick();
        need(stable_contender>=11&&ar_offer==Third&&owned()==3&&old_last_owed(),
             "preferred live contender or independently full third-AR denial was not observed under stall");
        take_R(Younger);
        until([&]{return rs[Third].slot.has_value();},"immutable distinct third AR did not enter the just-freed real leaf");
        need(capacity_final_edge==1&&rs[Younger].done&&!rs[Older].done&&!rs[Third].done&&old_last_owed()&&owned()==3,
             "third admission did not strictly follow the younger actual final host R");
        take_R(Older);take_R(Third);
        need(rs[Third].done&&rs[Older].returned==1&&!rs[Older].done&&old_last_owed()&&
             owned()==(1u<<*rs[Older].slot)&&bit(d.reader_ar_ready,1-*rs[Older].slot),
             "same-ID phase did not actually begin with a spare ready reader and one old physical debt");

        phase="same live ID held with spare leaf; real unrelated masked B while A1 still owed";
        launch(ReuseID);
        for(unsigned n=0;n<7;++n)tick();
        launch(Patch);
        until([&]{return owed(YWR);},"independent lane3 masked WRITE did not own a real PHY token");
        for(unsigned n=0;n<9;++n)tick();
        release_y=true;
        until([&]{return d.s_bvalid;},"real matching WRITE payment did not expose B");
        for(unsigned n=0;n<5;++n)tick();
        take_B(Patch);
        need(ar_offer==ReuseID&&old_last_owed()&&backing[Y]==merged_code&&
             held_y>=9&&b_during_old_last==1&&duplicate_hold>=7&&rmw_correction==1,
             "masked write or independent same-ID refusal wasn't physically observable while A1 owed");

        phase="A1 physical pays but same ID waits for the actual old RLAST and a later edge";
        release_a1=true;
        until([&]{return d.s_rvalid&&d.s_rlast;},"old final R did not follow its own accepted real READ");
        for(unsigned n=0;n<9;++n)tick();
        need(ar_offer==ReuseID&&held_r&&held_r->slot==*rs[Older].slot&&held_r->last&&d.reader_r_hold&&
             phy_paid[ALast]&&terminal[ALast]&&!rs[Older].done,
             "old final R debt was not retained after physical return with host still stalled");
        take_R(Older);
        until([&]{return rs[ReuseID].slot.has_value();},"same-ID successor did not pay on a later actual AR edge");
        take_R(ReuseID);
        need(d.axi_read_drained&&!owned()&&d.span_rsp_valid&&held_span_ar==4&&held_span_r==6&&held_span_b==1,
             "separate real AR/R/B traffic was not accepted under the same exact held span result");
        d.span_rsp_ready=1;tick();d.span_rsp_ready=0;
        for(unsigned n=0;n<8;++n)tick();
        need(format_count==1&&d.media_open&&!d.media_format_fault&&!d.media_format_valid&&
             span_admits==1&&span_results==1&&span.paid&&!span.active&&child_launches==1&&child_results==1&&
             scrub_escrows==1&&scrub_terms==1&&ar_total==4&&r_total==6&&aw_total==1&&w_total==1&&b_total==1&&
             lower_r==6&&lower_w==1&&guard_admits==8&&native_terms==Events&&rd==8&&wr==1&&phy_terms==Events&&
             equal_tag_paid==1&&younger_r_before_old_phy==1&&full_ar_hold>=7&&capacity_final_edge==1&&
             stable_contender>=11&&duplicate_hold>=16&&duplicate_final_edge==1&&ue_r==1&&
             rmw_correction==1&&b_during_old_last==1&&span_hold>=11&&d.axi_read_drained&&
             !d.s_rvalid&&!d.s_bvalid&&!d.span_busy&&!d.span_rsp_valid&&d.span_run_ready&&cursor==lane_len,
             "final actual child, AXI, native and modeled physical ledgers do not reconcile");
        for(unsigned x=0;x<Events;++x)need(cas[x]&&phy_paid[x]&&terminal[x],"unpaid exact physical or native event");
        for(unsigned l=0;l<lanes;++l)need(!live[l],"stranded independent lane transport");
        for(unsigned i=0;i<Images;++i)
            need(backing[i]==(i==Y?merged_code:i==D0?initial[D0]:clean[i]),
                 "unexpected rewrite, aliased backing or nonexact WSTRB merge");
        std::cout<<"PASS hbm3e_axi_banked_guarded_rs_span_read_pair_mounted checks="<<checks<<" cycles="<<cycle
                 <<" format_accepts="<<format_count<<" ar="<<ar_total<<" r="<<r_total
                 <<" aw="<<aw_total<<" w="<<w_total<<" b="<<b_total<<" lower_r="<<lower_r<<" lower_w="<<lower_w
                 <<" lane_admits="<<guard_admits<<" native_returns="<<native_terms
                 <<" phy_reads="<<rd<<" phy_writes="<<wr<<" phy_returns="<<phy_terms
                 <<" span_takes="<<span_admits<<" span_results="<<span_results<<" child_launches="<<child_launches
                 <<" child_results="<<child_results<<" scrub_escrows="<<scrub_escrows<<" scrub_returns="<<scrub_terms
                 <<" same_native_tag="<<equal_tag_paid<<" younger_r_before_older_phy="<<younger_r_before_old_phy
                 <<" full_ar_hold="<<full_ar_hold<<" capacity_rlast_edge="<<capacity_final_edge
                 <<" preferred_contender_hold="<<stable_contender<<" duplicate_ar_hold="<<duplicate_hold
                 <<" duplicate_rlast_edge="<<duplicate_final_edge<<" ue_r="<<ue_r<<" rmw_corrected_pulses="<<rmw_correction
                 <<" masked_wr_hold="<<held_y<<" b_during_older_last="<<b_during_old_last
                 <<" held_span_ar="<<held_span_ar<<" held_span_r="<<held_span_r<<" held_span_b="<<held_span_b
                 <<" span_hold="<<span_hold<<'\\n';
    }
"""


def project(source: bytes) -> bytes:
    if hashlib.sha256(source).hexdigest() != SOURCE_SHA256:
        raise ValueError("expected exact previously executed P92 C++ fixture")
    t = source.decode("utf-8", errors="strict")
    head = t[:t.index("constexpr unsigned lanes=4")]
    head = swap(head, "Vtb_hbm3e_axi_banked_guarded_rs_span_top.h",
                "Vtb_hbm3e_axi_banked_guarded_rs_span_read_pair_top.h")
    head = swap(head, """// Samples true pin fires at the rising edge. PHY returns, native ownership,
// ordered AXI R credits and registered span child receipts are separate ledgers.""",
                """// Samples true pin fires at the rising edge. Native client tags, per-ID host
// ownership, selected/held R and P91 span receipts have distinct ledgers.""")
    oracle = region(t, "template<class Wide,std::size_t N>", "struct ReadState {")
    transport_types = region(t, "struct WriteState {", "class Bench {")
    ledger = region(t, "    void need(", "    bool repair_held() const")
    reset = region(t, "    void reset() {", "    void launch(RDJob j)")
    launch = region(t, "    void launch(RDJob j)", "    void take_R(")
    launch = swap(launch, "need(!ar_offer&&!rs[j].opened", "need(!ar_offer&&!rs[j].slot")
    launch = swap(launch, "d.s_araddr=v.addr;", "d.s_araddr=address[v.first];")
    take_b = region(t, "    void take_B(", "    void check_public_results()")
    native = region(t, "    void check_native() {", "    void drive_phy()")
    native = swap(native, "==write_code(x)", "==write_code()")
    physical = region(t, "    void check_phy() {", "    RawReceipt raw_child(")
    physical = swap(physical, "code==(m.wr?write_code(x):Code{}),", "code==(m.wr?write_code():Code{}),")
    physical = swap(physical, 'if(x==PRead||x==YOld||x==YWR) need(repair_held(),"lane peer progress did not physically overlap the held repair");',
                    'if(x==BFirst) need(old_pair_owed(),"younger physical CAS did not overlap old PHY debt");\n'
                    '                    if(x==YOld||x==YWR) need(old_last_owed(),"masked RMW did not physically overlap older last PHY debt");')
    physical = swap(physical, "if(x==RepairWR||x==YWR)", "if(x==YWR)")
    physical = swap(physical, "                        if(l!=repair_lane&&repair_held())++peer_refs[l];\n", "")
    physical = swap(physical, "f.bytes==write_code(x)", "f.bytes==write_code()")
    raw = region(t, "    RawReceipt raw_child(", "    bool span_blocked() const")
    host = region(t, "    void check_host_requests() {", "    void check_closed()")
    host = swap(host, region(host, "        if(d.s_arvalid) {", "        if(d.s_awvalid&&d.s_awready) {"), HOST_AR)
    span_request = region(t, "    void check_span_request() {", "    void check_host_requests()")
    cold = region(t, "    void check_closed() {", "    void tick() {")
    cold = swap(cold, "&&!d.reader_ar_take&&!d.reader_r_take",
                "&&!d.pair_ar_offer&&!d.pair_ar_take&&!d.reader_ar_take&&!d.reader_r_take"
                "\n             &&!d.reader_owner_acquire&&!d.reader_owner_release&&!d.reader_owned&&!d.reader_r_offer")
    offer = region(t, "    void offer_span() {", "    void wrong_mount()")
    end = t[t.index("public:\n    explicit Bench"):]
    end = swap(end, "FAIL hbm3e_axi_banked_guarded_rs_span_top ",
               "FAIL hbm3e_axi_banked_guarded_rs_span_read_pair_top ")
    result = "".join((head, GEOMETRY, oracle, TOP_TYPES, transport_types, CORE, ledger, HELPERS, reset, launch,
                      R_CONTROL,take_b,FRONTIER,ADAPTER,native,PHY_DRIVE,physical,raw,SPAN,
                      span_request,host,cold,TICK,offer,WRONG,MOUNTED,end))
    return result.encode("utf-8")


def derive(source: bytes) -> bytes:
    b = project(source)
    if hashlib.sha256(b).hexdigest() != OUTPUT_SHA256:
        raise ValueError("P93 projected model driver differs from its sealed receipt")
    return b


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("p92_cpp", type=Path)
    parser.add_argument("out_dir", nargs="?", type=Path, help="fresh directory for one fixture driver")
    parser.add_argument("--check", action="store_true", help="validate without writing")
    a = parser.parse_args()
    if a.check == (a.out_dir is not None):
        parser.error("set exactly one of a fresh output directory or --check")
    b = derive(a.p92_cpp.read_bytes())
    if not a.check:
        a.out_dir.mkdir(exist_ok=False)
        with (a.out_dir / OUTPUT_NAME).open("xb") as f:
            f.write(b)
    print(f"{OUTPUT_SHA256} {len(b)} {OUTPUT_NAME}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

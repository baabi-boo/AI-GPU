#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive P94's physical final-beat, scalar and bulk fixture from exact P93."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

INPUT_SHA256 = "619e5a2fc9bd68c00dc865643b3dae1a39abbe4cfa2b0449c264054765635d40"
OUTPUT_SHA256 = "71011e3f8aa96e5fe9acb1672343e36445cdd6c32ca3737ecf67ea00a7c7a82f"
OUTPUT_NAME = "tb_hbm3e_axi_banked_guarded_rs_span_u64_top.cpp"


def region(s: str, start: str, end: str) -> str:
    if s.count(start) != 1 or s.count(end) != 1:
        raise ValueError(f"unexpected P93 source interval {start!r} .. {end!r}")
    first, last = s.index(start), s.index(end)
    if first >= last:
        raise ValueError(f"reversed P93 source interval {start!r} .. {end!r}")
    return s[first:last]


def swap(s: str, old: str, new: str, count: int = 1) -> str:
    if s.count(old) != count:
        raise ValueError(f"unexpected P93 source splice: {old.splitlines()[0]!r}")
    return s.replace(old, new)


GEOMETRY = """constexpr unsigned lanes=4,readers=2,writer=0,first_reader=1,scalar=3,first_patrol=4,guard_clients=8;
constexpr unsigned okay=0,slverr=2,decerr=3,read=0,write=1,scrub=2,rs_format=1;
constexpr unsigned span_tag=0x6b,span_cap=1,span_lane_cycles=1200,span_gap=2,span_mask=8;
constexpr Addr span_start=0xffffffc0ULL,span_end=0x100000000ULL;
constexpr Addr bad_start=span_start,bad_end=span_end+64;
constexpr Addr scalar_addr=0xfffffff8ULL,alias_addr=0x1fffffff8ULL,peer_addr=0xa1744040ULL;
constexpr std::uint64_t patch_mask=0x5500000000000000ULL,wrong_mask=patch_mask|1ULL;
constexpr unsigned beat_mask=0x3ffffff;
enum Image { Final, Peer, Images };
constexpr std::array<Addr,Images> address{span_start,peer_addr};
constexpr unsigned lane(Image i) {return unsigned((address[i]>>6)&3);}
constexpr unsigned local(Image i) {return unsigned(address[i]>>8);}
constexpr unsigned lane_addr(Image i) {return local(i)*64;}
constexpr bool bit(std::uint64_t m,unsigned i) {return (m>>i)&1;}
static_assert(lane(Final)==3 && lane(Peer)==1 && local(Final)==0xffffff &&
              lane_addr(Final)+64==0x40000000 && (local(Final)>>9)==0x7fff);
static_assert(scalar_addr+8==span_end && ((scalar_addr>>3)&7)==7 &&
              (scalar_addr>>6)==beat_mask && ((alias_addr>>6)&beat_mask)==beat_mask &&
              ((alias_addr>>3)&7)==7 && alias_addr+8==0x200000000ULL);
static_assert(bit(patch_mask,56)&&bit(patch_mask,58)&&bit(patch_mask,60)&&bit(patch_mask,62)&&
              !bit(patch_mask,28)&&!bit(patch_mask,57) && (wrong_mask&0xff)==1);

enum RDJob { Full, PeerBulk, Verify, Reads };
enum W64 { Patch64, AliasW, WrongLane, Writes64 };
enum R64 { AliasR, LaneR, WrongSize, Reads64 };
enum Event { ScrubRead, RepairWrite, PeerRead, ScalarOld, ScalarWrite, BulkRead, ScalarRead, BulkVerify, Events };
struct Media {Image image; bool wr,corrected,error;};
constexpr std::array<Media,Events> media{{
    {Final,false,true,false},{Final,true,false,false},{Peer,false,false,false},
    {Final,false,false,false},{Final,true,false,false},{Final,false,false,false},
    {Final,false,false,false},{Final,false,false,false}
}};
struct ReadTx {Image first; unsigned id,count; std::array<Event,2> cas;};
constexpr std::array<ReadTx,Reads> rtx{{
    {Final,0x91,1,{BulkRead,Events}},{Peer,0x2d,1,{PeerRead,Events}},{Final,0xf6,1,{BulkVerify,Events}}
}};
struct ScalarW {Addr addr; unsigned id,status; std::uint64_t strobes;};
constexpr std::array<ScalarW,Writes64> wtx{{
    {scalar_addr,0xa9,okay,patch_mask},{alias_addr,0x6c,decerr,patch_mask},{scalar_addr,0x8d,slverr,wrong_mask}
}};
struct ScalarR {Addr addr; unsigned id,size,status;};
constexpr std::array<ScalarR,Reads64> r64tx{{
    {alias_addr,0x43,3,decerr},{scalar_addr,0x7a,3,okay},{scalar_addr,0xce,6,slverr}
}};
constexpr std::array<std::array<Event,7>,lanes> lane_order{{
    {Events,Events,Events,Events,Events,Events,Events},
    {PeerRead,Events,Events,Events,Events,Events,Events},
    {Events,Events,Events,Events,Events,Events,Events},
    {ScrubRead,RepairWrite,ScalarOld,ScalarWrite,BulkRead,ScalarRead,BulkVerify}
}};
constexpr std::array<unsigned,lanes> lane_len{0,1,0,7};
enum Command : unsigned {Act,Pre,Rd,Wr,Ref};

"""

STATE = """struct ScalarWriteState {
    bool aw=false,w=false,b=false;
    Ticket ticket;
};
struct ScalarReadState {
    bool ar=false,r=false;
    Ticket ticket;
};
struct B64Head {
    unsigned id,status;
    bool operator==(const B64Head& h) const {return id==h.id&&status==h.status;}
};
struct ScalarDebt {
    bool wr;
    unsigned tag;
};
class Bench {
    Vtb_hbm3e_axi_banked_guarded_rs_span_u64_top d;
    const bool wrong_case;
    std::array<Beat,Images> payload{};
    std::array<Code,Images> clean{},backing{},initial{};
    Beat patch{},merged{},word7{};
    Code merged_code{};
    std::array<ReadState,Reads> rs{};
    std::array<std::optional<RDJob>,readers> active{};
    std::optional<RDJob> ar_offer;
    std::optional<RHead> held_r;
    unsigned prefer=0;
    std::array<ScalarWriteState,Writes64> w64{};
    std::array<ScalarReadState,Reads64> r64{};
    std::optional<W64> aw_offer64,w_offer64,wactive64,buffer64;
    std::optional<R64> ar_offer64,ractive64;
    std::optional<ScalarDebt> scalar_debt;
    std::optional<B64Head> held_b64;
    std::optional<RHead> held_r64;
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
    bool release_repair=false,release_scalar=false;
    unsigned cycle=0,checks=0,format_count=0,format_cycle=0,cold_span_hold=0,cold_w_hold=0;
    unsigned bulk_ar=0,bulk_r=0,sc_aw=0,sc_w=0,sc_b=0,sc_ar=0,sc_r=0;
    unsigned lower_bulk=0,lower_scalar_r=0,lower_scalar_w=0,guard_admits=0,native_terms=0,rd=0,wr=0,phy_terms=0;
    unsigned span_admits=0,span_results=0,child_launches=0,child_results=0,scrub_escrows=0,scrub_terms=0,span_hold=0;
    unsigned early_w=0,old_chain_hold=0,scalar_write_hold=0,peer_paid_old_owed=0,alias_r_during_write=0;
    unsigned full_r_while_b=0,lane_r_while_b=0,scalar_b_hold=0,rejected_b=0,rejected_r=0,after_reject_read=0;
    unsigned repair_guard_cycle=0,write_guard_cycle=0,full_guard_cycle=0;
    const char* phase="reset";

"""

HELPERS = """    unsigned owned() const {
        return unsigned(active[0].has_value())|(unsigned(active[1].has_value())<<1);
    }
    static bool onehot0(unsigned x) {return (x&(x-1))==0;}
    static Event read_event(RDJob j,unsigned i) {return rtx[j].cas[i];}
    bool repair_held() const {return owed(RepairWrite)&&!release_repair;}
    bool scalar_write_held() const {return owed(ScalarWrite)&&!release_scalar;}
    bool b_blocked() const {return d.s64_bvalid&&!d.s64_bready;}
    bool all_rejects_paid() const {
        return r64[AliasR].r&&r64[WrongSize].r&&w64[AliasW].b&&w64[WrongLane].b;
    }
    const Beat& value(Event x) const {
        switch(x) {
            case ScalarWrite: case ScalarRead: case BulkRead: case BulkVerify: return merged;
            default: return payload[media[x].image];
        }
    }
    const Code& write_code(Event x) const {return x==RepairWrite?clean[Final]:merged_code;}
    const Code& prewrite(Event x) const {return x==RepairWrite?initial[Final]:clean[Final];}
    void seed() {
        Beat canonical{};
        for(unsigned i=0;i<canonical.size();++i)canonical[i]=Byte(i);
        const std::array<Byte,8> parity{0xa9,0xdc,0x83,0xc2,0x20,0x87,0x5d,0x8b};
        const auto anchor=encode(canonical);
        need(std::equal(parity.begin(),parity.end(),anchor.begin()+64),"independent RS polynomial orientation changed");
        for(unsigned i=0;i<64;++i)payload[Final][i]=Byte(1+(37*i+19)%251);
        payload[Peer]=pattern(0x6a);
        for(unsigned i=0;i<Images;++i){clean[i]=encode(payload[i]);backing[i]=clean[i];}
        backing[Final][28]^=0xa1;backing[Final][57]^=0x13;initial=backing;
        for(unsigned i=0;i<64;++i){
            patch[i]=payload[Final][i]^Byte(1+(29*i+11)%255);
            merged[i]=bit(patch_mask,i)?patch[i]:payload[Final][i];
            need(patch[i]!=payload[Final][i]&&((merged[i]!=payload[Final][i])==bit(patch_mask,i)),
                 "weak independent WSTRB canary");
            if(i>=56)word7[i]=merged[i];
        }
        const std::array<Byte,8> expected{0x3e,0x79,0x3a,0xc3,0x36,0x12,0x2e,0x5c};
        merged_code=encode(merged);
        need(std::equal(expected.begin(),expected.end(),word7.begin()+56)&&
             clean[Final]!=clean[Peer]&&backing[Final]!=clean[Final]&&merged_code!=clean[Final],
             "scalar lane7, repaired image or peer payload aliased the expected backing");
    }
"""

SCALAR_DRIVE = """    void offer_w64(W64 j) {
        need(!w_offer64&&!w64[j].w,"scalar W offer reused an actual captured word");
        w_offer64=j;d.s64_wvalid=1;d.s64_wlast=1;d.s64_wstrb=wtx[j].strobes;pack(d.s64_wdata,patch);
    }
    void send_aw64(W64 j) {
        need(!aw_offer64&&!wactive64&&!w64[j].aw,"scalar AW offer overlaps a live AW/B owner");
        aw_offer64=j;d.s64_awvalid=1;d.s64_awaddr=wtx[j].addr;d.s64_awid=wtx[j].id;d.s64_awlen=0;
    }
    void offer_ar64(R64 j) {
        need(!ar_offer64&&!ractive64&&!r64[j].ar,"scalar AR offer overlaps a live AR/R owner");
        ar_offer64=j;d.s64_arvalid=1;d.s64_araddr=r64tx[j].addr;d.s64_arid=r64tx[j].id;
        d.s64_arsize=r64tx[j].size;d.s64_arlen=0;
    }
    void take_r64(R64 j) {
        until([&]{return d.s64_rvalid;},"missing actual scalar R from its accepted AR");
        need(ractive64==j&&d.s64_rid==r64tx[j].id,"scalar R belongs to wrong owner");
        d.s64_rready=1;tick();d.s64_rready=0;
        need(r64[j].r,"scalar RREADY did not pay exact held result");
    }
    void take_b64(W64 j) {
        until([&]{return d.s64_bvalid;},"missing actual scalar B from its accepted AW and W");
        need(wactive64==j&&d.s64_bid==wtx[j].id,"scalar B belongs to wrong owner");
        d.s64_bready=1;tick();d.s64_bready=0;
        need(w64[j].b,"scalar BREADY did not pay exact held result");
    }
"""

SCALAR_HOST = """    void check_scalar_host() {
        if(buffer64&&!d.scalar_w_buffer_valid) {
            need(wactive64==buffer64&&w64[*buffer64].aw&&w64[*buffer64].w,
                 "actual pre-AW W buffer vanished without its booked AW owner");
            buffer64.reset();
        }
        need(bool(d.scalar_w_buffer_valid)==bool(buffer64),"actual scalar W storage has no captured real W");
        if(d.s64_awvalid) {
            need(aw_offer64.has_value(),"unowned scalar AW offer");
            const auto j=*aw_offer64; const auto &t=wtx[j];
            need(d.s64_awaddr==t.addr&&d.s64_awid==t.id&&d.s64_awlen==0&&d.s64_awsize==3&&
                 d.s64_awburst==1&&!d.s64_awlock,"held scalar AW tuple changed");
            if(d.scalar_aw_take) {
                need(d.media_open&&!wactive64&&!w64[j].aw,"scalar accepted an already live AW owner");
                if(j==Patch64)need(buffer64==j&&repair_held(),"good scalar AW did not consume its proven early W during actual repair debt");
                w64[j].aw=true;wactive64=j;aw_offer64.reset();++sc_aw;
            }
        }
        if(d.s64_wvalid) {
            need(w_offer64.has_value(),"unowned scalar W offer");
            const auto j=*w_offer64;
            need(d.s64_wlast&&d.s64_wstrb==wtx[j].strobes&&unpack<64>(d.s64_wdata)==patch,
                 "held literal scalar W payload or byte enable changed");
            if(d.scalar_w_take) {
                need(d.media_open&&!buffer64&&!w64[j].w,"scalar W booked twice or before registered format");
                if(!wactive64) {
                    need(j==Patch64&&!d.s64_awvalid&&!aw_offer64,"unowned W advance was not the genuine pre-AW slot");
                    ++early_w;
                } else need(wactive64==j,"scalar W did not match its dedicated AW");
                w64[j].w=true;buffer64=j;w_offer64.reset();++sc_w;
            }
        }
        if(d.s64_arvalid) {
            need(ar_offer64.has_value(),"unowned scalar AR offer");
            const auto j=*ar_offer64;const auto &t=r64tx[j];
            need(d.s64_araddr==t.addr&&d.s64_arid==t.id&&d.s64_arsize==t.size&&d.s64_arlen==0&&
                 d.s64_arburst==1&&!d.s64_arlock,"held scalar AR tuple changed");
            if(d.scalar_ar_take) {
                need(d.media_open&&!ractive64&&!r64[j].ar,"scalar captured another live AR owner");
                if(j==AliasR)need(scalar_write_held()&&scalar_debt&&scalar_debt->wr&&d.scalar_guard_owed,
                                  "high alias not presented while legitimate matching scalar lower WRITE remained owed");
                if(j==LaneR)need(b_blocked()&&rs[Full].done&&!scalar_debt,
                                 "lane7 read did not enter after real full read, during held independent scalar B");
                ractive64=j;r64[j].ar=true;ar_offer64.reset();++sc_ar;
            }
        }
    }
    void check_scalar_results() {
        if(held_r64)need(d.s64_rvalid,"backpressured scalar R was withdrawn");
        if(held_b64)need(d.s64_bvalid,"backpressured scalar B was withdrawn");
        if(d.s64_rvalid) {
            need(ractive64.has_value(),"fabricated scalar R without actual AR");
            const auto j=*ractive64;const auto &t=r64tx[j];const bool good=j==LaneR;
            const RHead actual{0,d.s64_rid,d.s64_rresp,bool(d.s64_rlast),unpack<64>(d.s64_rdata)};
            const RHead expected{0,t.id,t.status,true,good?word7:Beat{}};
            need(actual==expected&&(!held_r64||*held_r64==actual),"scalar R lost addressed lane, other-lane zeros, ID/status/last or held tuple");
            if(good)need(r64[j].ticket.paid&&terminal[ScalarRead]&&phy_paid[ScalarRead]&&b_blocked(),
                         "legal lane7 R did not follow its real paid READ while scalar B was held");
            else need(!r64[j].ticket.tag&&!r64[j].ticket.guard,"local rejected scalar R allocated real guard work");
            if(j==AliasR)need(scalar_write_held()&&scalar_debt&&scalar_debt->wr&&d.scalar_guard_owed&&!d.scalar_guard_terminal&&!d.s64_bvalid,
                             "local alias R stole matching real scalar WRITE debt or leaked early B");
            if(!d.s64_rready)held_r64=actual;
            else {
                if(good)++lane_r_while_b;
                else ++rejected_r;
                if(j==AliasR)++alias_r_during_write;
                r64[j].r=true;ractive64.reset();held_r64.reset();++sc_r;
            }
        }
        if(d.s64_bvalid) {
            need(wactive64.has_value(),"fabricated scalar B without real AW and buffered literal W");
            const auto j=*wactive64;const auto& t=wtx[j];const bool good=j==Patch64;
            const B64Head actual{d.s64_bid,d.s64_bresp};
            need(w64[j].w&&w64[j].aw&&actual==B64Head{t.id,t.status}&&(!held_b64||*held_b64==actual),
                 "scalar B early, wrong typed/ID terminal, or changed status under backpressure");
            if(good)need(w64[j].ticket.paid&&terminal[ScalarWrite]&&phy_paid[ScalarWrite]&&backing[Final]==merged_code,
                         "good scalar B preceded matching actual masked physical WRITE and logical guard payment");
            else need(!w64[j].ticket.tag&&!w64[j].ticket.guard,"rejected scalar B booked guard/media work");
            if(!d.s64_bready) {
                held_b64=actual;
                if(good)++scalar_b_hold;
            } else {
                if(good)need(full_r_while_b==1&&lane_r_while_b==1&&rs[Full].done&&r64[LaneR].r,
                             "scalar B paid before independently observed bulk full and scalar lane7 R");
                else ++rejected_b;
                w64[j].b=true;wactive64.reset();held_b64.reset();++sc_b;
            }
        }
    }
"""

BULK = """    void check_bulk_results() {
        need(!d.s_bvalid,"unrequested bulk writer offered B");
        if(!d.s_rvalid)return;
        const unsigned slot=d.reader_r_sel;
        const RHead actual{slot,d.s_rid,d.s_rresp,bool(d.s_rlast),unpack<64>(d.s_rdata)};
        need(bit(d.reader_r_eligible,slot)&&actual==expect_head(slot)&&(!held_r||*held_r==actual),
             "bulk R changed selected real owner, payload, status, or held tuple");
        const auto j=*active[slot];auto &s=rs[j];
        if(!d.s_rready){held_r=actual;return;}
        if(j==PeerBulk) {
            need(repair_held()&&rs[Full].slot&&*rs[Full].slot!=slot&&rs[Full].ticket[0].guard&&
                 w64[Patch64].ticket.guard&&!d.s64_bvalid&&!terminal[BulkRead],
                 "independent second reader did not really complete with the same-beat chain and oldest repair still owed");
            ++peer_paid_old_owed;
        } else if(j==Full) {
            need(b_blocked()&&terminal[ScalarWrite]&&phy_paid[ScalarWrite]&&!w64[Patch64].b,
                 "full original 64-byte read was not actually paid while the completed scalar B was held");
            ++full_r_while_b;
        } else {
            need(all_rejects_paid()&&cas[BulkVerify]&&phy_paid[BulkVerify]&&backing[Final]==merged_code,
                 "final full readback did not occur physically after all exact local rejections");
            ++after_reject_read;
        }
        need(actual.last&&!s.done,"chosen one-beat bulk transaction returned extra data");
        ++s.returned;++bulk_r;prefer=1-slot;held_r.reset();active[slot].reset();s.done=true;
    }

    void check_bulk_admission() {
        if(!d.s_arvalid)return;
        need(ar_offer.has_value(),"unowned bulk AR offer");
        const auto j=*ar_offer;const auto &t=rtx[j];auto &s=rs[j];
        need(d.s_araddr==address[t.first]&&d.s_arid==t.id&&unsigned(d.s_arlen)+1==t.count&&
             d.s_arsize==6&&d.s_arburst==1&&!d.s_arlock,"held bulk AR tuple changed");
        if(d.pair_ar_take) {
            const unsigned slot=d.reader_ar_sel;
            need(slot<readers&&!active[slot]&&!s.slot&&!bit(d.reader_owned,slot)&&
                 d.reader_ar_take==(1u<<slot)&&bit(d.reader_ar_ready,slot)&&!wrong_case,
                 "new bulk AR did not enter an actual pre-existing free reader");
            if(j==Full)need(repair_held()&&w64[Patch64].ticket.guard,
                            "full same-beat AR booked before the admitted scalar owner and real old repair");
            if(j==PeerBulk)need(repair_held()&&rs[Full].slot&&*rs[Full].slot!=slot&&rs[Full].ticket[0].guard,
                                "peer bulk did not acquire actual second reader before the same-beat request could finish");
            if(j==Verify)need(all_rejects_paid()&&!scalar_debt&&!wactive64&&!ractive64,
                              "fresh full readback AR preceded actual payment of local rejects");
            active[slot]=j;s.slot=slot;ar_offer.reset();++bulk_ar;
        }
    }

"""

SCALAR_AND_INGRESS = """    void check_scalar_bridge() {
        const unsigned c=scalar;
        const bool request=bit(d.bridge_req_fire,c), response=bit(d.bridge_rsp_fire,c);
        need(bool(d.scalar_guard_owed)==bool(scalar_debt)&&bool(d.scalar_guard_terminal)==response,
             "actual scalar leaf debt/terminal did not match its own escrowed typed guard owner");
        need(!d.scalar_guard_read_corrected_pulse&&!d.scalar_guard_write_corrected_pulse,
             "scalar clean post-repair transactions incorrectly signaled a corrected guard return");
        if(bit(d.bridge_req_valid,c)) {
            need(!scalar_debt,"dedicated scalar client offered a second independent guard debt");
            const bool wr=d.bridge_req_op[c]==write;
            need(d.bridge_req_beat[c]==beat_mask&&(wr||d.bridge_req_op[c]==read),
                 "scalar legal final beat was truncated, wrapped or lost its true direction");
            if(wr) {
                need(wactive64==Patch64&&w64[Patch64].w&&!w64[Patch64].ticket.tag&&repair_held()&&
                     d.bridge_req_strobe[c]==patch_mask&&unpack<64>(d.bridge_req_data[c])==patch,
                     "scalar W lost full buffered WDATA, lane7 WSTRB, repair phase or exact logical owner");
            } else {
                need(ractive64==LaneR&&!r64[LaneR].ticket.tag&&b_blocked()&&
                     d.bridge_req_strobe[c]==0&&unpack<64>(d.bridge_req_data[c])==Beat{},
                     "rejected AR or legal scalar read emitted a foreign guard request or nonzero operand");
            }
            if(request) {
                const unsigned tag=d.bridge_req_tag[c];
                scalar_debt=ScalarDebt{wr,tag};
                if(wr){w64[Patch64].ticket.tag=tag;++lower_scalar_w;}
                else {r64[LaneR].ticket.tag=tag;++lower_scalar_r;}
            }
        }
        if(response) {
            need(scalar_debt.has_value(),"returned scalar guard terminal without an exact outstanding client");
            const auto own=*scalar_debt;
            auto &ticket=own.wr?w64[Patch64].ticket:r64[LaneR].ticket;
            const Event x=own.wr?ScalarWrite:ScalarRead;
            need(ticket.guard&&!ticket.paid&&ticket.tag==own.tag&&d.bridge_rsp_tag[c]==own.tag&&
                 d.bridge_rsp_op[c]==(own.wr?write:read)&&terminal[x]&&phy_paid[x]&&
                 !bit(d.bridge_rsp_error,c)&&!bit(d.bridge_rsp_corrected,c)&&
                 unpack<64>(d.bridge_rsp_data[c])==(own.wr?Beat{}:merged),
                 "scalar guard return used wrong full tag/op or lacked its actual exact physical/native payment");
            ticket.paid=true;scalar_debt.reset();
        }
    }

    void check_admissions() {
        for(unsigned l=0;l<lanes;++l) {
            const unsigned mask=d.lane_guard_fire[l];
            need(onehot0(mask),"multiple actual admissions on one physical lane");
            for(unsigned c=0;c<guard_clients;++c)if(bit(mask,c)) {
                const unsigned b=d.lane_guard_beat[l][c],op=d.lane_guard_op[l][c],tag=d.lane_guard_tag[l][c];
                if(c>=first_reader&&c<scalar) {
                    const unsigned slot=c-first_reader;
                    need(active[slot].has_value(),"lane accepted an unsolicited dedicated bulk reader");
                    const auto j=*active[slot];auto &s=rs[j];
                    unsigned i=s.returned;
                    while(i<s.issued&&s.ticket[i].tag!=tag)++i;
                    need(i<s.issued&&!s.ticket[i].guard&&op==read,"real bulk lane guard lost its dedicated client/tag");
                    const auto im=media[read_event(j,i)].image;
                    need(l==lane(im)&&b==local(im),"real bulk lane/beat was decoded incorrectly");
                    if(j==Full) {
                        need(repair_held()&&w64[Patch64].ticket.guard&&write_guard_cycle<cycle,
                             "full bulk guard was not actually behind the scalar W and matching older repair");
                        full_guard_cycle=cycle;
                    }
                    s.ticket[i].guard=true;
                } else if(c==scalar) {
                    need(scalar_debt&&scalar_debt->tag==tag&&l==lane(Final)&&b==local(Final)&&
                         op==(scalar_debt->wr?write:read),"scalar guard lost client tag, stripe, full beat or direction");
                    auto &ticket=scalar_debt->wr?w64[Patch64].ticket:r64[LaneR].ticket;
                    need(!ticket.guard&&ticket.tag==tag,"duplicated actual scalar lane admission");
                    if(scalar_debt->wr) {
                        need(repair_held()&&span.guard_tag&&repair_guard_cycle<cycle&&!rs[Full].ticket[0].guard,
                             "scalar W did not actually book after older SCRUB and before the full bulk waiter");
                        write_guard_cycle=cycle;
                    } else need(b_blocked()&&rs[Full].done,"legal scalar R did not book in the held B interval");
                    ticket.guard=true;
                } else if(c>=first_patrol) {
                    need(span.active&&span.launched&&span.reserved&&l==lane(Final)&&c==first_patrol+l&&
                         span.escrow_tag==tag&&!span.guard_tag&&span.escrow_cycle<cycle&&op==scrub&&b==local(Final),
                         "trusted max-address SCRUB guard lost exact tag, escrow, stripe or beat");
                    span.guard_tag=tag;repair_guard_cycle=cycle;
                } else need(false,"unrequested original bulk writer reached a real lane guard");
                ++guard_admits;
            }
        }
    }
    bool guard_owns(Event x) const {
        switch(x) {
            case ScrubRead: return span.guard_tag.has_value();
            case RepairWrite: return span.guard_tag&&terminal[ScrubRead];
            case PeerRead: return rs[PeerBulk].ticket[0].guard&&repair_held();
            case ScalarOld: return w64[Patch64].ticket.guard&&terminal[RepairWrite]&&phy_paid[RepairWrite];
            case ScalarWrite: return w64[Patch64].ticket.guard&&terminal[ScalarOld];
            case BulkRead: return rs[Full].ticket[0].guard&&terminal[ScalarWrite]&&phy_paid[ScalarWrite];
            case ScalarRead: return r64[LaneR].ticket.guard&&rs[Full].done&&b_blocked();
            case BulkVerify: return rs[Verify].ticket[0].guard&&all_rejects_paid();
            default: return false;
        }
    }
"""

SPAN_RESULT = """    void check_span_receipt() {
        if(span.held)need(d.span_rsp_valid,"backpressured final-beat span receipt was withdrawn");
        if(!span.active) {
            need(!d.span_busy&&!d.span_rsp_valid,"unowned span busy or result");
            return;
        }
        need(d.span_busy&&!d.span_run_ready&&d.span_rsp_launch_mask==(span.launched?span_mask:0)&&
             d.span_rsp_receipt_mask==(span.received?span_mask:0),"span lost actual lane3 launch/receipt mask");
        if(!span.received)need(!d.span_rsp_valid,"span returned before matching actual repair and child receipt");
        if(!d.span_rsp_valid)return;
        const OuterReceipt raw{
            d.span_rsp_tag,d.span_rsp_status,d.span_rsp_start_addr,d.span_rsp_end_addr,d.span_rsp_plan_end_addr,
            d.span_rsp_target_mask,d.span_rsp_launch_mask,d.span_rsp_receipt_mask,
            d.span_rsp_total_attempted,d.span_rsp_total_clean,d.span_rsp_total_repaired,
            {projected_lane(0),projected_lane(1),projected_lane(2),projected_lane(3)}
        };
        need(!span.paid&&span.received&&span.launched&&span.child_cycle<cycle&&
             terminal[RepairWrite]&&phy_paid[RepairWrite]&&raw.tag==span_tag&&raw.status==okay&&
             raw.start==span_start&&raw.end==span_end&&raw.plan_end==span_end&&
             raw.target==span_mask&&raw.launch==span_mask&&raw.received==span_mask&&
             raw.attempted==1&&raw.clean==0&&raw.repaired==1&&
             raw.lane==std::array<RawReceipt,lanes>{RawReceipt{},RawReceipt{},RawReceipt{},span.child},
             "stable 33-bit aperture, repaired local cursor/mask or exact paid raw child projection changed");
        if(span.held)need(raw==*span.held,"joined receipt changed under independent scalar and bulk traffic");
        if(d.span_rsp_ready) {
            need(span.held&&all_rejects_paid()&&rs[Verify].done&&d.axi_read_drained&&!scalar_debt,
                 "test paid span before actual independent full proof reached the final readback");
            span.active=false;span.paid=true;span.held.reset();++span_results;
        } else {span.held=raw;++span_hold;}
    }
"""

TICK = """    void tick() {
        need(cycle<5500,"bounded mounted scalar/global native witness exhausted");
        d.clk=0;drive_phy();d.eval();
        need(!d.refresh_overdue&&!d.phy_protocol_fault&&!d.guard_protocol_fault&&!d.lane_guard_protocol_fault&&
             !d.router_protocol_fault&&!d.span_protocol_fault&&!d.patrol_protocol_fault&&!d.axi_write_protocol_fault&&
             !d.axi_read_protocol_fault&&!d.axi_read_corrected_pulse&&!d.axi_rmw_corrected_pulse&&!d.scalar_protocol_fault,
             "reader/writer/scalar/patrol/physical path raised unexpected diagnostics");
        check_format();
        need(bool(d.writer_aw_offer)==bool(d.media_open&&d.s_awvalid)&&
             bool(d.writer_w_offer)==bool(d.media_open&&d.s_wvalid)&&
             bool(d.writer_aw_take)==bool(d.s_awvalid&&d.s_awready)&&
             bool(d.writer_w_take)==bool(d.s_wvalid&&d.s_wready)&&!d.writer_aw_take&&!d.writer_w_take,
             "unrequested bulk writer took work or lost private format gating");
        need(bool(d.scalar_aw_offer)==bool(d.media_open&&d.s64_awvalid)&&
             bool(d.scalar_w_offer)==bool(d.media_open&&d.s64_wvalid)&&
             bool(d.scalar_ar_offer)==bool(d.media_open&&d.s64_arvalid)&&
             bool(d.scalar_aw_take)==bool(d.s64_awvalid&&d.s64_awready)&&
             bool(d.scalar_w_take)==bool(d.s64_wvalid&&d.s64_wready)&&
             bool(d.scalar_ar_take)==bool(d.s64_arvalid&&d.s64_arready),
             "scalar private leaf offer/capture disagreed with the real registered format and public handshakes");
        check_frontier();
        if(repair_held()&&w64[Patch64].ticket.guard&&rs[Full].ticket[0].guard) {
            need(!bit(d.phy_cpl_valid,lane(Final))&&!bit(d.lane_native_req_valid,lane(Final))&&
                 !d.s64_bvalid&&!d.span_rsp_valid&&!terminal[RepairWrite]&&backing[Final]==initial[Final],
                 "actually accepted same-beat W/F or span bypassed matching outstanding repair WRITE");
            ++old_chain_hold;
        }
        if(scalar_write_held()) {
            need(!bit(d.phy_cpl_valid,lane(Final))&&!bit(d.lane_native_req_valid,lane(Final))&&
                 !d.s64_bvalid&&!terminal[ScalarWrite]&&!terminal[BulkRead]&&backing[Final]==clean[Final],
                 "actual same-beat F, B or stored merged bytes escaped the second outstanding WRITE");
            ++scalar_write_hold;
        }
        check_span_receipt();
        check_bulk_results();check_scalar_results();check_bulk_bridge();check_scalar_bridge();
        check_admissions();check_native();check_phy();check_span_path();
        const bool c_ar=d.pair_ar_take,c_saw=d.scalar_aw_take,c_sw=d.scalar_w_take,c_sar=d.scalar_ar_take;
        const bool c_format=d.format_take,c_span=d.span_take;
        check_bulk_admission();check_scalar_host();check_span_request();
        d.clk=1;d.eval();++cycle;
        d.clk=0;
        if(c_ar)d.s_arvalid=0;
        if(c_saw)d.s64_awvalid=0;
        if(c_sw)d.s64_wvalid=0;
        if(c_sar)d.s64_arvalid=0;
        if(c_format)d.media_format_valid=0;
        if(c_span)d.span_run_valid=0;
        d.eval();
    }
"""

WRONG = """    void wrong_mount() {
        phase="cold literal scalar W alone; then both unchanged hosts/large span through the wrong first format";
        offer_w64(Patch64);
        for(unsigned n=0;n<4;++n)tick();
        need(cold_w_hold==4&&!d.scalar_w_buffer_valid&&!d.s64_awvalid&&d.s64_wvalid&&!sc_w,
             "cold pre-AW W alone did not exercise an actual empty scalar store");
        send_aw64(Patch64);offer_ar64(LaneR);offer_span();launch(Full);
        d.s_awvalid=1;d.s_awaddr=span_start;d.s_awid=0xbf;d.s_awlen=0;
        d.s_wvalid=1;d.s_wlast=1;d.s_wstrb=~std::uint64_t(0);pack(d.s_wdata,patch);
        d.s_rready=d.s_bready=d.s64_rready=d.s64_bready=d.span_rsp_ready=1;
        for(unsigned n=0;n<7;++n)tick();
        d.media_format=0;d.media_format_valid=1;
        until([&]{return d.media_format_fault;},"wrong first format never closed through its actual accepted declaration");
        d.media_format=rs_format;d.media_format_valid=1;
        until([&]{return closed_refs[0]&&closed_refs[1]&&closed_refs[2]&&closed_refs[3];},
              "wrong mount blocked actual REF on a physical lane");
        for(unsigned n=0;n<8;++n)tick();
        need(format_count==1&&d.media_format_fault&&!d.media_format_ready&&!d.media_open&&
             d.media_format_valid&&d.media_format==rs_format&&d.s_awvalid&&d.s_wvalid&&d.s_arvalid&&
             d.s_awaddr==span_start&&d.s_awid==0xbf&&d.s_awlen==0&&d.s_wlast&&
             d.s_wstrb==~std::uint64_t(0)&&unpack<64>(d.s_wdata)==patch&&d.s_araddr==span_start&&d.s_arid==rtx[Full].id&&
             d.s64_awvalid&&d.s64_wvalid&&d.s64_arvalid&&d.s64_awaddr==scalar_addr&&d.s64_awid==wtx[Patch64].id&&
             d.s64_wlast&&d.s64_wstrb==patch_mask&&unpack<64>(d.s64_wdata)==patch&&
             d.s64_araddr==scalar_addr&&d.s64_arid==r64tx[LaneR].id&&d.s64_arsize==3&&
             d.span_run_valid&&d.span_run_start_addr==bad_start&&d.span_run_end_addr==bad_end&&
             span.offered&&!span.active&&!span.paid&&!owned()&&!scalar_debt&&!buffer64&&!d.scalar_w_buffer_valid&&
             !sc_aw&&!sc_w&&!sc_b&&!sc_ar&&!sc_r&&!bulk_ar&&!bulk_r&&!span_admits&&!span_results&&
             !child_launches&&!child_results&&!scrub_escrows&&!scrub_terms&&!lower_bulk&&!lower_scalar_r&&!lower_scalar_w&&
             !guard_admits&&!rd&&!wr&&!native_terms&&!phy_terms&&cold_span_hold>=16&&initial==backing,
             "cold rejected format captured real host work or invented a terminal/demand/persistent store change");
        std::cout<<"PASS hbm3e_axi_banked_guarded_rs_span_u64_wrong_first checks="<<checks<<" cycles="<<cycle
                 <<" format_accepts="<<format_count<<" format_fault="<<unsigned(d.media_format_fault)
                 <<" bulk_ar="<<bulk_ar<<" bulk_r="<<bulk_r<<" scalar_aw="<<sc_aw<<" scalar_w="<<sc_w
                 <<" scalar_b="<<sc_b<<" scalar_ar="<<sc_ar<<" scalar_r="<<sc_r
                 <<" cold_w_alone="<<cold_w_hold<<" held_malformed="<<cold_span_hold
                 <<" span_takes="<<span_admits<<" span_results="<<span_results
                 <<" lane_admits="<<guard_admits<<" phy_reads="<<rd<<" phy_writes="<<wr
                 <<" closed_ref0="<<closed_refs[0]<<" closed_ref1="<<closed_refs[1]
                 <<" closed_ref2="<<closed_refs[2]<<" closed_ref3="<<closed_refs[3]<<'\\n';
        // Leave all denied pre-existing VALID offers immutable at process end.
    }
"""

MOUNTED = """    void reject_write(W64 j) {
        need(j==AliasW||j==WrongLane,"not a deterministic local W reject");
        send_aw64(j);
        until([&]{return w64[j].aw;},"rejected tuple did not enter real scalar AW");
        need(!d.s64_bvalid&&!w64[j].w,"scalar reject fabricated B before its declared actual W");
        for(unsigned n=0;n<3;++n)tick();
        need(!d.s64_bvalid&&!w64[j].w&&!scalar_debt,"scalar reject did not wait for literal W");
        offer_w64(j);
        until([&]{return w64[j].w&&d.s64_bvalid;},"local scalar error did not consume literal W and publish its typed B");
        for(unsigned n=0;n<5;++n)tick();
        take_b64(j);
        need(!scalar_debt&&backing[Final]==merged_code,"held local B rejection changed the actual legal low alias");
    }

    void mounted() {
        phase="one registered mount; literal scalar W early and true final-beat SCRUB repair";
        offer_w64(Patch64);offer_span();
        for(unsigned n=0;n<8;++n)tick();
        d.media_format=rs_format;d.media_format_valid=1;
        until([&]{return d.media_open;},"legal RS1 mount did not register");
        until([&]{return w64[Patch64].w&&repair_held();},"genuine pre-AW W buffer or actual final-beat repair WR never became live");
        need(early_w==1&&cold_w_hold==9&&cold_span_hold==9&&buffer64==Patch64&&d.scalar_w_buffer_valid&&
             !w64[Patch64].aw&&!d.s64_awvalid&&!d.scalar_guard_owed&&span.active&&span.launched&&
             terminal[ScrubRead]&&phy_paid[ScrubRead]&&!terminal[RepairWrite]&&backing[Final]==initial[Final],
             "real pre-AW W slot or physically accepted repair was not observed independently");
        phase="real older same-beat SCRUB, scalar W, and full bulk guard chain; other bulk engine pays peer";
        send_aw64(Patch64);
        until([&]{return w64[Patch64].ticket.guard;},"actual scalar WRITE never bought lane3 guard behind true old repair");
        launch(Full);
        until([&]{return rs[Full].ticket[0].guard;},"true full bulk READ never bought third same-beat guard slot");
        launch(PeerBulk);
        until([&]{return rs[PeerBulk].slot.has_value();},"independent peer did not book a second distinct bulk reader");
        for(unsigned n=0;n<9;++n)tick();
        take_R(PeerBulk);
        need(peer_paid_old_owed==1&&old_chain_hold>=9&&repair_guard_cycle<write_guard_cycle&&
             write_guard_cycle<full_guard_cycle&&repair_held()&&d.scalar_guard_owed&&!terminal[BulkRead],
             "causal actual same-beat guard order, independent peer R or lower WRITE debt not established");

        phase="pay exact old repair; hold actual scalar masked WRITE and pay only the local high alias R";
        release_repair=true;
        until([&]{return scalar_write_held();},"real scalar masked RMW did not reach its second actual matching WRITE CAS");
        need(terminal[RepairWrite]&&phy_paid[RepairWrite]&&terminal[ScalarOld]&&phy_paid[ScalarOld]&&
             backing[Final]==clean[Final]&&!d.s64_bvalid&&!terminal[BulkRead]&&d.scalar_guard_owed,
             "scalar physical RMW did not read the exact repaired old data behind matching repair payment");
        offer_ar64(AliasR);
        for(unsigned n=0;n<9;++n)tick();
        take_r64(AliasR);
        need(alias_r_during_write==1&&scalar_write_hold>=9&&scalar_write_held()&&
             d.scalar_guard_owed&&!d.s64_bvalid&&!terminal[BulkRead],
             "local high-alias R did not pay independently across actual unpaid scalar WRITE");
        release_scalar=true;
        until([&]{return d.s64_bvalid&&d.s_rvalid;},"paid scalar WRITE failed to expose independent B and full merged bulk R");
        take_R(Full);
        need(full_r_while_b==1&&b_blocked()&&!scalar_debt&&backing[Final]==merged_code,
             "first full 64B R did not really pay while original scalar B remained held");
        offer_ar64(LaneR);
        until([&]{return d.s64_rvalid;},"scalar lane7 legal AR did not produce real masked R under old B");
        for(unsigned n=0;n<6;++n)tick();
        take_r64(LaneR);take_b64(Patch64);
        need(lane_r_while_b==1&&scalar_b_hold>=6&&w64[Patch64].b&&backing[Final]==merged_code,
             "scalar lane7 read or typed original B was not independently paid");

        phase="real high alias W, prohibited WSTRB, and wrong-size rejects; fresh exact full media readback";
        reject_write(AliasW);reject_write(WrongLane);
        offer_ar64(WrongSize);
        until([&]{return d.s64_rvalid;},"local wrong-size AR did not publish its real typed R");
        for(unsigned n=0;n<4;++n)tick();
        take_r64(WrongSize);
        launch(Verify);
        until([&]{return rs[Verify].slot.has_value();},"fresh full post-reject bulk AR did not reach a real reader");
        take_R(Verify);
        until([&]{return d.span_rsp_valid;},"real span result did not remain available after independent scalar/bulk traffic");
        d.span_rsp_ready=1;tick();d.span_rsp_ready=0;
        for(unsigned n=0;n<8;++n)tick();
        need(format_count==1&&d.media_open&&!d.media_format_fault&&!d.media_format_valid&&
             span_admits==1&&span_results==1&&span.paid&&!span.active&&child_launches==1&&child_results==1&&
             scrub_escrows==1&&scrub_terms==1&&bulk_ar==3&&bulk_r==3&&sc_aw==3&&sc_w==3&&sc_b==3&&sc_ar==3&&sc_r==3&&
             lower_bulk==3&&lower_scalar_w==1&&lower_scalar_r==1&&guard_admits==6&&native_terms==Events&&rd==6&&wr==2&&
             phy_terms==Events&&early_w==1&&peer_paid_old_owed==1&&old_chain_hold>=9&&
             scalar_write_hold>=9&&alias_r_during_write==1&&full_r_while_b==1&&lane_r_while_b==1&&scalar_b_hold>=6&&
             rejected_b==2&&rejected_r==2&&after_reject_read==1&&span_hold>=6&&d.axi_read_drained&&
             !d.s_rvalid&&!d.s64_bvalid&&!d.s64_rvalid&&!scalar_debt&&!d.scalar_guard_owed&&!buffer64&&
             !d.scalar_w_buffer_valid&&!d.span_busy&&!d.span_rsp_valid&&d.span_run_ready&&cursor==lane_len&&
             backing[Final]==merged_code&&backing[Peer]==clean[Peer],
             "final exact scalar/bulk/span/native ledgers, repaired media and rejected aliases do not reconcile");
        for(unsigned x=0;x<Events;++x)need(cas[x]&&phy_paid[x]&&terminal[x],"one required actual CAS/native terminal was not paid");
        for(unsigned l=0;l<lanes;++l)need(!live[l],"stranded physical lane-local debt");
        std::cout<<"PASS hbm3e_axi_banked_guarded_rs_span_u64_mounted checks="<<checks<<" cycles="<<cycle
                 <<" format_accepts="<<format_count<<" bulk_ar="<<bulk_ar<<" bulk_r="<<bulk_r
                 <<" scalar_aw="<<sc_aw<<" scalar_w="<<sc_w<<" scalar_b="<<sc_b
                 <<" scalar_ar="<<sc_ar<<" scalar_r="<<sc_r<<" lower_bulk="<<lower_bulk
                 <<" lower_scalar_w="<<lower_scalar_w<<" lower_scalar_r="<<lower_scalar_r
                 <<" lane_admits="<<guard_admits<<" native_returns="<<native_terms
                 <<" phy_reads="<<rd<<" phy_writes="<<wr<<" phy_returns="<<phy_terms
                 <<" span_takes="<<span_admits<<" span_results="<<span_results<<" child_launches="<<child_launches
                 <<" child_results="<<child_results<<" scrub_escrows="<<scrub_escrows<<" scrub_returns="<<scrub_terms
                 <<" early_w="<<early_w<<" old_chain_hold="<<old_chain_hold<<" peer_paid_old_owed="<<peer_paid_old_owed
                 <<" scalar_write_hold="<<scalar_write_hold<<" alias_r_during_write="<<alias_r_during_write
                 <<" full_r_while_b="<<full_r_while_b<<" lane_r_while_b="<<lane_r_while_b<<" scalar_b_hold="<<scalar_b_hold
                 <<" rejected_b="<<rejected_b<<" rejected_r="<<rejected_r<<" after_reject_read="<<after_reject_read
                 <<" span_hold="<<span_hold<<'\\n';
    }
"""


def project(source: bytes) -> bytes:
    if hashlib.sha256(source).hexdigest() != INPUT_SHA256:
        raise ValueError("expected exact previously executed P93 C++ driver")
    t = source.decode("utf-8", errors="strict")
    head = t[:t.index("constexpr unsigned lanes=4")]
    head = swap(head, "Vtb_hbm3e_axi_banked_guarded_rs_span_read_pair_top.h",
                "Vtb_hbm3e_axi_banked_guarded_rs_span_u64_top.h")
    head = swap(head, """// Samples true pin fires at the rising edge. Native client tags, per-ID host
// ownership, selected/held R and P91 span receipts have distinct ledgers.""",
                """// True rising-edge pin fires. The dedicated scalar client, both bulk readers,
// the patrol and actual typed PHY terminals are tracked separately.""")
    pure = region(t, "template<class Wide,std::size_t N>", "struct WriteState {")
    flight = region(t, "struct Flight {", "class Bench {")
    ledger = region(t, "    void need(", "    unsigned owned() const")
    reset = region(t, "    void reset() {", "    void launch(RDJob j)")
    reset = swap(reset, "        d.foreground_busy_hint=d.span_run_valid=d.span_rsp_ready=0;",
                 """        d.s64_awvalid=d.s64_wvalid=d.s64_bready=d.s64_arvalid=d.s64_rready=0;
        d.s64_awaddr=d.s64_araddr=0;d.s64_awid=d.s64_arid=0;d.s64_awlen=d.s64_arlen=0;
        d.s64_awsize=d.s64_arsize=3;d.s64_awburst=d.s64_arburst=1;d.s64_awlock=d.s64_arlock=0;
        d.s64_wstrb=0;d.s64_wlast=0;pack(d.s64_wdata,Beat{});
        d.foreground_busy_hint=d.span_run_valid=d.span_rsp_ready=0;""")
    launch = region(t, "    void launch(RDJob j)", "    void launch(WRJob j)")
    take = region(t, "    void take_R(RDJob j)", "    void take_B(WRJob j)")
    front = region(t, "    RHead expect_head(", "    void check_results()")
    front = front[:front.index("        if(ar_offer==Third")]+"    }\n"
    adapter = region(t, "    void check_adapter() {", "    void check_admissions()")
    adapter = region(adapter, "        for(unsigned slot=0;slot<readers;++slot)", "        if(bit(d.bridge_req_valid,writer))")
    adapter = swap(adapter, region(adapter, "                if(x==BFirst) {", "                s.ticket[i].paid=true;"), "")
    adapter = swap(adapter, "++lower_r;", "++lower_bulk;")
    adapter = """    void check_bulk_bridge() {
        need(!bit(d.bridge_req_valid,writer)&&!bit(d.bridge_rsp_valid,writer),
             "unrequested bulk writer booked lower work");
"""+adapter+"    }\n"
    native = region(t, "    void check_native() {", "    void drive_phy()")
    native = swap(native, "write_code()", "write_code(x)")
    drive = region(t, "    void drive_phy() {", "    void check_phy() {")
    drive = swap(drive, "if((x==AFirst&&!release_a0)||(x==ALast&&!release_a1)||(x==BLast&&!release_b1)||(x==YWR&&!release_y))continue;",
                 "if((x==RepairWrite&&!release_repair)||(x==ScalarWrite&&!release_scalar))continue;")
    phys = region(t, "    void check_phy() {", "    RawReceipt raw_child(")
    phys = swap(phys, "write_code()", "write_code(x)", 2)
    phys = swap(phys, region(phys, "                    if(x==BFirst)", "                    f.token="),
                """                    if(x==PeerRead)need(repair_held()&&w64[Patch64].ticket.guard&&rs[Full].ticket[0].guard,
                                        "true peer CAS did not overlap old repair and accepted same-beat debts");
                    if(x==ScalarOld)need(backing[Final]==clean[Final]&&phy_paid[RepairWrite],
                                         "actual scalar RMW CAS did not sample clean repaired OLD");
                    if(m.wr)need(backing[m.image]==prewrite(x),"modeled bytes changed before matching WRITE ACK");
""")
    phys = swap(phys, "backing[m.image]==initial[m.image]&&f.bytes==write_code(x)",
                "backing[m.image]==prewrite(x)&&f.bytes==write_code(x)")
    raw = region(t, "    RawReceipt raw_child(", "    void check_span_receipt()")
    span_path = region(t, "    void check_span_path() {", "    void check_span_request() {")
    span_path = swap(span_path, "lane(S)", "lane(Final)")
    span_path = swap(span_path, "lane_addr(S)", "lane_addr(Final)", 3)
    span_path = swap(span_path, "address[S]", "address[Final]")
    span_path = swap(span_path, "terminal[SRead]&&phy_paid[SRead]", "terminal[RepairWrite]&&phy_paid[RepairWrite]")
    span_path = swap(span_path, "!bit(d.scrub_rsp_corrected,l)", "bit(d.scrub_rsp_corrected,l)")
    span_path = swap(span_path, "lane_addr(Final)+64,1,1,0,false", "lane_addr(Final)+64,1,0,1,false")
    span_path = swap(span_path, "clean SCRUB result did not settle exact actual lower lane/read owner",
                     "repaired SCRUB result did not settle its exact actual write/read owner")
    span_request = region(t, "    void check_span_request() {", "    void check_host_requests() {")
    cold = region(t, "    void check_closed() {", "    void tick() {")
    cold = swap(cold, "&&d.axi_read_drained",
                """&&d.axi_read_drained&&
             !d.s64_awready&&!d.s64_wready&&!d.s64_arready&&!d.s64_bvalid&&!d.s64_rvalid&&
             !d.scalar_aw_offer&&!d.scalar_w_offer&&!d.scalar_ar_offer&&!d.scalar_aw_take&&!d.scalar_w_take&&
             !d.scalar_ar_take&&!d.scalar_w_buffer_valid&&!d.scalar_guard_owed&&!d.scalar_guard_terminal""")
    cold = swap(cold, "        if(span.offered)++cold_span_hold;",
                "        if(span.offered)++cold_span_hold;\n        if(d.s64_wvalid&&!d.s64_awvalid)++cold_w_hold;")
    cold = swap(cold, "!d.span_take&&!d.writer_aw_take&&!d.writer_w_take&&!d.reader_ar_take,",
                """!d.span_take&&!d.writer_aw_take&&!d.writer_w_take&&!d.reader_ar_take&&
                 !d.scalar_aw_take&&!d.scalar_w_take&&!d.scalar_ar_take&&!d.scalar_w_buffer_valid,""")
    offer = region(t, "    void offer_span() {", "    void early_w() {")
    end = t[t.index("public:\n    explicit Bench"):]
    end = swap(end, "FAIL hbm3e_axi_banked_guarded_rs_span_read_pair_top ",
               "FAIL hbm3e_axi_banked_guarded_rs_span_u64_top ")
    b = "".join((head,GEOMETRY,pure,flight,STATE,ledger,HELPERS,reset,launch,take,SCALAR_DRIVE,front,
                 BULK,SCALAR_HOST,adapter,SCALAR_AND_INGRESS,native,drive,phys,raw,SPAN_RESULT,
                 span_path,span_request,cold,TICK,offer,WRONG,MOUNTED,end))
    return b.encode("utf-8")


def derive(source: bytes) -> bytes:
    b = project(source)
    if hashlib.sha256(b).hexdigest() != OUTPUT_SHA256:
        raise ValueError("P94 projected model driver differs from its sealed receipt")
    return b


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("p93_cpp", type=Path)
    parser.add_argument("out_dir", nargs="?", type=Path, help="fresh directory for the generated C++ driver")
    parser.add_argument("--check", action="store_true", help="validate without writing")
    a = parser.parse_args()
    if a.check == (a.out_dir is not None):
        parser.error("set exactly one of a fresh output directory or --check")
    b = derive(a.p93_cpp.read_bytes())
    if not a.check:
        a.out_dir.mkdir(exist_ok=False)
        with (a.out_dir/OUTPUT_NAME).open("xb") as f:
            f.write(b)
    print(f"{OUTPUT_SHA256} {len(b)} {OUTPUT_NAME}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

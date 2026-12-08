#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the real protected host-fill/loan test from exact P94 model bytes."""

from __future__ import annotations
import argparse
import hashlib
from pathlib import Path

INPUT_SHA256 = "71011e3f8aa96e5fe9acb1672343e36445cdd6c32ca3737ecf67ea00a7c7a82f"
OUTPUT_SHA256 = "69c682cefa9f932396964f608e3abb1f0fd6afba01e367b83a3604b67adba477"
OUTPUT_NAME = "tb_hbm3e_axi_banked_guarded_rs_span_u64_fill_top.cpp"


def section(t: str, beg: str, end: str) -> str:
    if t.count(beg) != 1 or t.count(end) != 1:
        raise ValueError(f"unexpected P94 section {beg!r} .. {end!r}")
    i, j = t.index(beg), t.index(end)
    if i >= j:
        raise ValueError(f"reversed P94 section {beg!r} .. {end!r}")
    return t[i:j]


def swap(t: str, old: str, new: str, count: int = 1) -> str:
    if t.count(old) != count:
        raise ValueError(f"unexpected P94 splice: {old.splitlines()[0]!r}")
    return t.replace(old, new)


GEOM = """constexpr unsigned lanes=4,readers=2,writer=0,first_reader=1,scalar=3;
constexpr unsigned okay=0,slverr=2,read=0,write=1,rs_format=1;
constexpr unsigned pending=0,prepared=1,media_failure=2,no_write=4;
constexpr unsigned fill_awid=0x5a;
constexpr std::uint32_t epoch=0x0101005a,next_epoch=0x0102005a;
constexpr Addr source_base=0x3000,source_end=0x3040,source_word=0x3008;
enum Mode { Mounted, Zero, MediaFail, Wrong };
enum Image { Source, Peer, MetaLo, MetaHi, Outside, Images };
constexpr std::array<Addr,Images> address{source_base,0x3140,0x3180,0x31c0,0x32c0};
constexpr unsigned lane(Image i) {return unsigned((address[i]>>6)&3);}
constexpr unsigned local(Image i) {return unsigned(address[i]>>8);}
constexpr bool bit(std::uint64_t m,unsigned i) {return (m>>i)&1;}
static_assert(lane(Source)==0 && local(Source)==0x30 && (source_base>>6)==0xc0 &&
              lane(Peer)==1 && lane(MetaLo)==2 && lane(MetaHi)==3 && lane(Outside)==3 &&
              local(MetaHi)==0x31 && local(Outside)==0x32 && ((source_word>>3)&7)==1);
enum RDJob { PeerBulk, Meta0Bulk, Meta1Bulk, SourceBulk, Reads };
enum BW { Unarmed, Unrelated, Fill, MetaDeny, AfterRelease, Prearm, Noop, BulkWrites };
enum SW { ScalarSource, ScalarMeta, ScalarWrites };
enum Event { OtherWR, FillWR, PeerRD, ScalarRD, Meta0RD, Meta1RD, SourceRD, Events };
struct Media {Image image; bool wr;};
constexpr std::array<Media,Events> media{{
    {Outside,true},{Source,true},{Peer,false},{Source,false},{MetaLo,false},{MetaHi,false},{Source,false}
}};
struct ReadTx {Image first; unsigned id,count; std::array<Event,2> cas;};
constexpr std::array<ReadTx,Reads> rtx{{
    {Peer,0x91,1,{PeerRD,Events}},{MetaLo,0xa2,1,{Meta0RD,Events}},
    {MetaHi,0xb3,1,{Meta1RD,Events}},{Source,0xc4,1,{SourceRD,Events}}
}};
struct BulkTx {Image image; unsigned id; std::uint64_t strobe;};
constexpr auto full=~std::uint64_t(0);
constexpr std::array<BulkTx,BulkWrites> btx{{
    {Source,fill_awid,full},{Outside,fill_awid,full},{Source,fill_awid,full},
    {MetaLo,0x68,full},{Source,fill_awid,full},{Source,fill_awid,full},{Source,fill_awid,0}
}};
struct ScalarTx {Addr addr; unsigned id; std::uint64_t strobe;};
constexpr std::array<ScalarTx,ScalarWrites> stx{{
    {source_word,0x37,0x000000000000ff00ULL},{0x31f8,0x49,0xff00000000000000ULL}
}};
constexpr unsigned audit_rid=0x7a;
constexpr std::array<Byte,30> compressed{{
    0x8f,0x19,0x73,0xa6,0x4c,0xe2,0x05,0xbd,0x80,0x08,0x00,0x05,0xf0,0x01,0xb3,
    0x4f,0xe9,0x10,0x22,0x7d,0xc6,0x51,0x5a,0x89,0xa4,0x03,0xfc,0x37,0x62,0xdd
}};
constexpr std::array<std::array<Event,3>,lanes> lane_order{{
    {FillWR,ScalarRD,SourceRD},{PeerRD,Events,Events},{Meta0RD,Events,Events},{OtherWR,Meta1RD,Events}
}};
constexpr std::array<unsigned,lanes> lane_len{3,1,1,2};
enum Command : unsigned {Act,Pre,Rd,Wr,Ref};

"""

STATE = """struct HostWrite {
    bool aw=false,w=false,b=false,up=false,done=false;
};
struct BHead {
    unsigned id,status;
    bool operator==(const BHead& h) const {return id==h.id&&status==h.status;}
};
struct Exchange {
    Event event;
    unsigned op,beat,tag;
    Beat data;
    std::uint64_t strobe;
    bool deny,forward=false,guard=false,paid=false;
};
struct Loan {
    std::uint32_t epoch,base,end;
    bool operator==(const Loan& x) const {return epoch==x.epoch&&base==x.base&&end==x.end;}
};

class Bench {
    Vtb_hbm3e_axi_banked_guarded_rs_span_u64_fill_top d;
    const Mode mode;
    std::array<Beat,Images> payload{};
    std::array<Code,Images> clean{},backing{};
    Beat fill_data{},outside_data{},deny_data{},scalar_word{};
    Code fill_code{},outside_code{};
    std::array<ReadState,Reads> rs{};
    std::array<std::optional<RDJob>,readers> active{};
    std::optional<RDJob> ar_offer;
    std::optional<RHead> held_r,held_scalar_r;
    std::optional<BHead> held_b,held_scalar_b;
    unsigned prefer=0;

    std::array<HostWrite,BulkWrites> ws{};
    std::array<HostWrite,ScalarWrites> ss{};
    std::optional<BW> aw_offer,w_offer,wactive;
    std::optional<SW> s_aw_offer,s_w_offer,s_active,s_buffer;
    bool s_read_offer=false,s_read_active=false,s_read_done=false,s_read_up=false,s_read_paid=false;
    std::array<std::optional<Exchange>,2> exchange{};
    std::array<std::optional<Flight>,lanes> live{};
    std::array<std::array<std::optional<unsigned>,8>,lanes> rows{};
    std::array<unsigned,lanes> cursor{},closed_refs{},peer_refs{};
    std::array<bool,Events> cas{},phy_paid{},terminal{};

    std::optional<std::uint32_t> arm_offer,lease_owner;
    std::optional<Loan> held_loan;
    bool bind_offer=false,loan_owned=false,release_offer=false,release_check=false,released=false;
    bool release_fill=false,fill_wire_req=false,fill_wire_rsp=false,fill_wire_clean=false;
    unsigned cycle=0,checks=0,format_count=0,arms=0,loans=0,releases=0,release_edges=0;
    unsigned bulk_aw=0,bulk_w=0,bulk_b=0,bulk_ar=0,bulk_r=0,sc_aw=0,sc_w=0,sc_b=0,sc_ar=0,sc_r=0;
    unsigned lower_bulk=0,guard_admits=0,native_terms=0,rd=0,wr=0,phy_terms=0,phy_errors=0;
    unsigned denied_bulk=0,denied_scalar=0,fill_capture=0,fill_observed_req=0,fill_observed_rsp=0;
    unsigned old_b_after_arm=0,prearm_b_after_arm=0,fill_wr_hold=0,fill_b_hold=0,loan_hold=0;
    unsigned peer_while_fill=0,audit_while_b=0,closed_early_w=0,newer_arm=0,overlap_span_hold=0;
    const char* phase="reset";

"""

MODEL = """    unsigned owned() const {
        return unsigned(active[0].has_value())|(unsigned(active[1].has_value())<<1);
    }
    static bool onehot0(unsigned x) {return (x&(x-1))==0;}
    static Event read_event(RDJob j,unsigned i) {return rtx[j].cas[i];}
    bool fill_held() const {return owed(FillWR)&&!release_fill;}
    bool fill_b_blocked() const {return wactive==Fill&&d.s_bvalid&&!d.s_bready;}
    bool media_error(Event x) const {return mode==MediaFail&&x==FillWR;}
    bool prearm_paid() const {return ws[Prearm].b;}
    bool selected_b() const {return mode==Zero?ws[Noop].b:ws[Fill].b;}
    const Beat& bulk_data(BW j) const {
        if(j==Fill||j==Noop)return fill_data;
        if(j==Unrelated)return outside_data;
        return deny_data;
    }
    bool bulk_deny(BW j) const {return j!=Fill&&j!=Unrelated&&j!=Noop;}
    unsigned bulk_status(BW j) const {return bulk_deny(j)||(j==Fill&&mode==MediaFail)?slverr:okay;}
    const Beat& value(Event x) const {
        switch(x){
            case OtherWR:return outside_data;
            case FillWR:case ScalarRD:case SourceRD:return fill_data;
            default:return payload[media[x].image];
        }
    }
    const Code& write_code(Event x) const {return x==OtherWR?outside_code:fill_code;}
    void seed() {
        Beat canonical{};
        for(unsigned i=0;i<canonical.size();++i)canonical[i]=Byte(i);
        const std::array<Byte,8> parity{0xa9,0xdc,0x83,0xc2,0x20,0x87,0x5d,0x8b};
        const auto anchor=encode(canonical);
        need(std::equal(parity.begin(),parity.end(),anchor.begin()+64),"independent RS parity orientation changed");
        for(unsigned i=0;i<Images;++i){
            payload[i]=pattern(0x15+29*i);clean[i]=encode(payload[i]);backing[i]=clean[i];
            for(unsigned j=0;j<i;++j)need(clean[i]!=clean[j]&&address[i]!=address[j],"fixture backing keys aliased");
        }
        fill_data=pattern(0xc7);outside_data=pattern(0xdd);deny_data=pattern(0x97);
        std::copy(compressed.begin(),compressed.end(),fill_data.begin()+8);
        std::copy_n(fill_data.begin()+8,8,scalar_word.begin()+8);
        fill_code=encode(fill_data);outside_code=encode(outside_data);
        need(fill_code!=clean[Source]&&outside_code!=clean[Outside]&&
             encode(deny_data)!=fill_code&&encode(deny_data)!=clean[MetaLo]&&encode(deny_data)!=clean[MetaHi],
             "full host fill/deny sentinels are not independently distinguishable");
    }
"""

DRIVE = """    void begin_aw(BW j) {
        need(!aw_offer&&!wactive&&!ws[j].aw,"bulk AW reused an outstanding or paid owner");
        aw_offer=j;d.s_awvalid=1;d.s_awaddr=address[btx[j].image];d.s_awid=btx[j].id;d.s_awlen=0;
    }
    void begin_w(BW j) {
        need(!w_offer&&!ws[j].w,"bulk W reused a held or paid beat");
        w_offer=j;d.s_wvalid=1;d.s_wlast=1;d.s_wstrb=btx[j].strobe;pack(d.s_wdata,bulk_data(j));
    }
    void submit(BW j) {
        begin_aw(j);until([&]{return ws[j].aw;},"bulk AW did not allocate real host owner");
        begin_w(j);until([&]{return ws[j].w;},"literal bulk W did not pay its original AW");
    }
    void take_b(BW j) {
        until([&]{return d.s_bvalid;},"missing actual bulk B");
        need(wactive==j&&d.s_bid==btx[j].id,"bulk B ready was aimed at an incorrect owner");
        d.s_bready=1;tick();d.s_bready=0;
        need(ws[j].b,"actual bulk B handshake did not close its owner");
    }
    void begin_scalar_aw(SW j) {
        need(!s_aw_offer&&!s_active&&!ss[j].aw,"scalar AW reused a live owner");
        s_aw_offer=j;d.s64_awvalid=1;d.s64_awaddr=stx[j].addr;d.s64_awid=stx[j].id;d.s64_awlen=0;
    }
    void begin_scalar_w(SW j) {
        need(!s_w_offer&&!ss[j].w,"scalar W reused a live offer");
        s_w_offer=j;d.s64_wvalid=1;d.s64_wlast=1;d.s64_wstrb=stx[j].strobe;pack(d.s64_wdata,deny_data);
    }
    void begin_scalar_read() {
        need(!s_read_offer&&!s_read_active&&!s_read_done,"scalar audit repeated");
        s_read_offer=true;d.s64_arvalid=1;d.s64_araddr=source_word;d.s64_arid=audit_rid;d.s64_arlen=0;
    }
    void deny_scalar(SW j) {
        begin_scalar_aw(j);until([&]{return ss[j].aw;},"scalar reject AW was not really accepted");
        begin_scalar_w(j);
        until([&]{return ss[j].w&&d.s64_bvalid;},"true scalar W denied via no real B");
        for(unsigned i=0;i<4;++i)tick();
        d.s64_bready=1;tick();d.s64_bready=0;need(ss[j].b,"scalar deny B did not really pay");
    }
    void deny_bulk(BW j) {
        submit(j);until([&]{return d.s_bvalid;},"true unqualified bulk WRITE no real local B");
        for(unsigned i=0;i<4;++i)tick();
        take_b(j);
    }
    void offer_arm(std::uint32_t id) {
        need(!arm_offer&&!lease_owner,"new trusted arm overlapped current scope");
        arm_offer=id;d.fill_arm_epoch=id;d.fill_arm_awid=fill_awid;d.fill_arm_valid=1;
    }
    void offer_bind() {
        need(!bind_offer&&!loan_owned&&!loans,"unqualified duplicate use of same actual loan");
        bind_offer=true;d.fill_bind_valid=1;d.fill_bind_epoch=epoch;
    }
"""

HOST = """    void check_host() {
        if(d.s_awvalid) {
            need(aw_offer.has_value(),"unowned bulk AW");
            const auto j=*aw_offer;const auto &t=btx[j];
            need(d.s_awaddr==address[t.image]&&d.s_awid==t.id&&d.s_awlen==0&&d.s_awsize==6&&
                 d.s_awburst==1&&!d.s_awlock,"held exact bulk AW changed shape or identity");
            if(d.writer_aw_take) {
                need(d.media_open&&!wactive&&!ws[j].aw,"bulk AW allocated two physical host owners");
                ws[j].aw=true;wactive=j;aw_offer.reset();++bulk_aw;
            }
        }
        if(d.s_wvalid) {
            need(w_offer&&d.s_wlast&&d.s_wstrb==btx[*w_offer].strobe&&unpack<64>(d.s_wdata)==bulk_data(*w_offer),
                 "held actual bulk W changed literal data, strobes or WLAST");
            if(d.writer_w_take) {
                const auto j=*w_offer;
                need(d.media_open&&wactive==j&&ws[j].aw&&!ws[j].w,"bulk W did not belong to actual old AW");
                ws[j].w=true;w_offer.reset();++bulk_w;
            }
        }
        if(d.s_arvalid) {
            need(ar_offer.has_value(),"unowned bulk AR");
            const auto j=*ar_offer;const auto &t=rtx[j];
            need(d.s_araddr==address[t.first]&&d.s_arid==t.id&&d.s_arlen==0&&d.s_arsize==6&&
                 d.s_arburst==1&&!d.s_arlock,"held bulk AR changed its immutable tuple");
            if(d.pair_ar_take) {
                const unsigned slot=d.reader_ar_sel;
                need(slot<readers&&!active[slot]&&!rs[j].slot&&!bit(d.reader_owned,slot)&&
                     bit(d.reader_ar_ready,slot)&&d.reader_ar_take==(1u<<slot)&&mode==Mounted,
                     "bulk AR did not enter a real previously available P74");
                if(j==PeerBulk)need(fill_held(),"independent bulk AR did not enter during actual fill PHY WRITE debt");
                else need(released&&ws[AfterRelease].b&&ss[ScalarSource].b&&ss[ScalarMeta].b&&ws[MetaDeny].b,
                          "fresh protected readback entered before actual release and all negative host receipts");
                active[slot]=j;rs[j].slot=slot;ar_offer.reset();++bulk_ar;
            }
        }
        if(s_buffer&&!d.scalar_w_buffer_valid) {
            need(s_active==s_buffer&&ss[*s_buffer].aw&&ss[*s_buffer].w,
                 "scalar W buffer left without its actual AW/W owner");
            s_buffer.reset();
        }
        need(bool(d.scalar_w_buffer_valid)==bool(s_buffer),"hidden scalar W buffer capture");
        if(d.s64_awvalid) {
            need(s_aw_offer.has_value(),"unowned scalar AW");
            const auto j=*s_aw_offer;const auto &t=stx[j];
            need(d.s64_awaddr==t.addr&&d.s64_awid==t.id&&d.s64_awlen==0&&d.s64_awsize==3&&
                 d.s64_awburst==1&&!d.s64_awlock,"scalar AW changed exact id/lane geometry");
            if(d.scalar_aw_take) {
                need(d.media_open&&!s_active&&!ss[j].aw,"scalar AW captured without format or with old owner");
                ss[j].aw=true;s_active=j;s_aw_offer.reset();++sc_aw;
            }
        }
        if(d.s64_wvalid) {
            need(s_w_offer&&d.s64_wlast&&d.s64_wstrb==stx[*s_w_offer].strobe&&unpack<64>(d.s64_wdata)==deny_data,
                 "scalar W literal owner/strobe changed");
            if(d.scalar_w_take) {
                const auto j=*s_w_offer;
                need(d.media_open&&s_active==j&&!s_buffer&&!ss[j].w,"scalar W had no intended open AW owner");
                ss[j].w=true;s_buffer=j;s_w_offer.reset();++sc_w;
            }
        }
        if(d.s64_arvalid) {
            need(s_read_offer&&d.s64_araddr==source_word&&d.s64_arid==audit_rid&&d.s64_arsize==3&&
                 d.s64_arlen==0&&d.s64_arburst==1&&!d.s64_arlock,"scalar audit AR changed its authentic tuple");
            if(d.scalar_ar_take) {
                need(!s_read_active&&!s_read_done&&fill_b_blocked()&&fill_wire_clean,
                     "audit did not actually enter while original fill B was held");
                s_read_offer=false;s_read_active=true;++sc_ar;
            }
        }
    }

    void check_results() {
        if(d.s_rvalid) {
            const unsigned slot=d.reader_r_sel;
            const RHead actual{slot,d.s_rid,d.s_rresp,bool(d.s_rlast),unpack<64>(d.s_rdata)};
            need(bit(d.reader_r_eligible,slot)&&actual==expect_head(slot)&&(!held_r||*held_r==actual),
                 "bulk exact R did not match the true selected lower/host owner");
            const auto j=*active[slot];
            if(!d.s_rready)held_r=actual;
            else {
                if(j==PeerBulk){need(fill_held()&&!d.s_bvalid,"peer actual host R did not pay while fill physically owed");++peer_while_fill;}
                auto &s=rs[j];need(!s.done&&actual.last,"unexpected second bulk R on single-beat audit");
                ++s.returned;s.done=true;active[slot].reset();held_r.reset();prefer=1-slot;++bulk_r;
            }
        }
        if(held_b)need(d.s_bvalid,"held original bulk B withdrawn");
        if(d.s_bvalid) {
            need(wactive.has_value(),"made-up bulk B without accepted AW and W");
            const auto j=*wactive; const auto &s=ws[j];
            const BHead h{d.s_bid,d.s_bresp};
            need(s.aw&&s.w&&!s.b&&h==BHead{btx[j].id,bulk_status(j)}&&(!held_b||*held_b==h)&&
                 (j==Noop?(!s.up&&!s.done):(s.up&&s.done)),"original bulk B escaped its actual stable owner/result");
            if(!d.s_bready){held_b=h;if(j==Fill)++fill_b_hold;}
            else {
                if(j==Unrelated) {
                    need(lease_owner==epoch&&!ws[Fill].aw&&!fill_wire_req&&!d.fill_source_b_paid,
                         "old same-ID B was not demonstrably older than the qualifying signed AW");
                    ++old_b_after_arm;
                }
                if(j==Prearm) {
                    need(lease_owner==epoch&&!ws[Noop].aw&&!d.fill_source_b_paid,
                         "accepted pre-arm source AW incorrectly obtained future authorization");
                    ++prearm_b_after_arm;
                }
                if(j==Fill||j==Noop)need(!d.loan_valid&&!d.fill_bind_ready&&!d.fill_source_b_paid,
                                          "same-edge original B was used as already registered credit");
                ws[j].b=true;wactive.reset();held_b.reset();++bulk_b;
            }
        }
        if(held_scalar_b)need(d.s64_bvalid,"held original scalar B withdrawn");
        if(d.s64_bvalid) {
            need(s_active.has_value(),"made-up scalar B without actual AW/W");
            const auto j=*s_active;const auto &s=ss[j];
            const BHead h{d.s64_bid,d.s64_bresp};
            need(s.aw&&s.w&&s.up&&s.done&&!s.b&&h==BHead{stx[j].id,slverr}&&(!held_scalar_b||*held_scalar_b==h),
                 "scalar local error B lost exact typed protected return or original ID");
            if(!d.s64_bready)held_scalar_b=h;
            else {ss[j].b=true;s_active.reset();held_scalar_b.reset();++sc_b;}
        }
        if(held_scalar_r)need(d.s64_rvalid,"held scalar audit R withdrawn");
        if(d.s64_rvalid) {
            const RHead h{0,d.s64_rid,d.s64_rresp,bool(d.s64_rlast),unpack<64>(d.s64_rdata)};
            need(s_read_active&&s_read_paid&&terminal[ScalarRD]&&h==RHead{0,audit_rid,okay,true,scalar_word}&&
                 (!held_scalar_r||*held_scalar_r==h)&&fill_b_blocked(),
                 "scalar audit leaked bytes or lacked actual ordered physical return during held original B");
            if(!d.s64_rready)held_scalar_r=h;
            else {s_read_active=false;s_read_done=true;held_scalar_r.reset();++sc_r;++audit_while_b;}
        }
    }
"""

POLICY = """    void check_policy() {
        const bool original=lease_owner==epoch;
        const bool should_w=original&&fill_wire_clean;
        const bool should_b=original&&selected_b();
        const bool success=should_w&&should_b&&mode==Mounted;
        const bool parked=should_b&&(mode==Zero||mode==MediaFail);
        const unsigned status=success?prepared:
                              original&&mode==MediaFail&&fill_wire_rsp?media_failure:
                              original&&mode==Zero&&ws[Noop].b?no_write:pending;
        need(bool(d.fill_lease_active)==bool(lease_owner)&&d.fill_lease_epoch==lease_owner.value_or(0)&&
             bool(d.fill_source_b_paid)==should_b&&bool(d.fill_source_prepared)==success&&
             d.fill_status==status&&bool(d.fill_quarantined)==parked,
             "measured selected original B, exact fill status, registered loan credit or lease lifetime diverged");
        // B-only suppression controls should still exercise the real B sink.
        // Absence of the allowed observer is likewise tested by the positive
        // requiring the retained clean lower flag before it takes the loan.
        if(!should_w)need(!d.fill_source_write_paid,"fill write-paid appeared before a true clean lower completion");
        if(success)need(d.fill_source_write_paid,"real c0/host B were paid but no retained clean fill observation");
        if(held_loan)need(d.loan_valid,"held trusted loan VALID was withdrawn");
        const bool loan_fire=d.loan_valid&&d.loan_ready;
        need(loan_fire==bool(d.fill_bind_valid&&d.fill_bind_ready),
             "public bind and actual downstream loan did not accept on the very same edge");
        if(d.fill_bind_valid)need(bind_offer&&d.fill_bind_epoch==epoch,"unowned or mutated held fill bind command");
        if(d.loan_valid) {
            const Loan tuple{d.loan_epoch,d.loan_source_base,d.loan_source_end};
            need(success&&bind_offer&&!loan_owned&&!loans&&tuple==Loan{epoch,source_base,source_end}&&
                 (!held_loan||*held_loan==tuple),"loan exposed before genuine scope or changed exact held range/identity");
            if(loan_fire){++loans;loan_owned=true;bind_offer=false;held_loan.reset();}
            else {held_loan=tuple;++loan_hold;}
        } else {
            need(!d.loan_epoch&&!d.loan_source_base&&!d.loan_source_end,"absent loan exposed residual tuple");
            if(!success)need(!d.fill_bind_ready,"fill bind became ready without genuine clean registered source credit");
        }
        if(d.fill_arm_valid) {
            need(arm_offer&&d.fill_arm_epoch==*arm_offer&&d.fill_arm_awid==fill_awid,"fresh trusted arm tuple mutated");
            if(d.fill_arm_ready) {
                need(d.media_open&&!lease_owner&&!release_check&&mode!=Wrong,"actual arm illegally reused a live lease");
                if(*arm_offer==next_epoch) {
                    need(released&&releases==1&&mode==Mounted,"newer arm entered before staged release qualified");
                    ++newer_arm;
                } else need(*arm_offer==epoch&&!arms,"initial actual arm repeated");
                lease_owner=*arm_offer;arm_offer.reset();++arms;
            }
        }
        if(d.loan_release_valid) {
            need(release_offer&&d.loan_release_epoch==epoch,"exact held trusted release tuple mutated");
            if(d.loan_release_ready) {
                need(loan_owned&&lease_owner==epoch&&!release_check&&!d.fill_release_fire,
                     "release request paid before actual loan or collapsed checked release edge");
                release_offer=false;release_check=true;++releases;
                return; // release check is a later edge, not this accepted release request.
            }
        }
        need(bool(d.fill_release_fire)==release_check,"exact accepted release did not have a distinct checked edge");
        if(d.fill_release_fire) {
            need(lease_owner==epoch&&loan_owned&&!d.fill_arm_ready,"release allowed same-edge arm/reuse");
            release_check=false;lease_owner.reset();loan_owned=false;released=true;++release_edges;
        }
    }
"""

EXCHANGE = """    void book_exchange() {
        need(d.exchange_req_fire==(d.exchange_req_valid&d.exchange_req_ready)&&
             d.exchange_rsp_fire==(d.exchange_rsp_valid&d.exchange_rsp_ready)&&
             bool(d.scalar_guard_owed)==bool(exchange[1])&&
             bool(d.scalar_guard_terminal)==bit(d.exchange_rsp_fire,1),
             "actual filter edge or scalar prefilter debt/typed upstream response accounting mismatched");
        bool bulk_fill=false,bulk_reject=false,scalar_reject=false;
        for(unsigned q=0;q<2;++q) {
            if(!bit(d.exchange_req_valid,q))continue;
            need(!exchange[q],"same actual frontend offered another request into one filter debt");
            const unsigned op=d.exchange_req_op[q],beat=d.exchange_req_beat[q],tag=d.exchange_req_tag[q];
            const auto data=unpack<64>(d.exchange_req_data[q]);const auto strb=d.exchange_req_strobe[q];
            Event event=Events;bool deny=false;
            if(q==0) {
                need(wactive.has_value(),"bulk exchange req has no original accepted AW/W");
                const auto j=*wactive;const auto &t=btx[j];
                need(j!=Noop&&ws[j].aw&&ws[j].w&&!ws[j].up&&op==write&&beat==(address[t.image]>>6)&&
                     data==bulk_data(j)&&strb==t.strobe,
                     "bulk upstream protected/filter request lost exact shape, owner, data or lane");
                deny=bulk_deny(j);
                if(j==Fill)need(d.lease_permit_source_fill&&lease_owner==epoch,
                                "actual qualified fill request did not follow a newly accepted post-arm source AW");
                if(j==Prearm||j==AfterRelease)need(!d.lease_permit_source_fill,"old source AW inherited a live write permit");
                if(!deny)event=j==Fill?FillWR:OtherWR;
                if(bit(d.exchange_req_fire,q)){ws[j].up=true;bulk_fill=j==Fill;bulk_reject=deny;}
            } else if(op==write) {
                need(s_active&&ss[*s_active].aw&&ss[*s_active].w&&!ss[*s_active].up&&
                     beat==(stx[*s_active].addr>>6)&&strb==stx[*s_active].strobe&&data==deny_data&&
                     loan_owned&&lease_owner==epoch,
                     "scalar forbidden write did not preserve actual owner, benign lane strobe or lease phase");
                deny=true;
                if(bit(d.exchange_req_fire,q)){ss[*s_active].up=true;scalar_reject=true;}
            } else {
                need(op==read&&s_read_active&&!s_read_up&&beat==(source_base>>6)&&strb==0&&data==Beat{}&&fill_b_blocked(),
                     "scalar audit filter read was malformed, unowned or not independent of held original B");
                event=ScalarRD;
                if(bit(d.exchange_req_fire,q))s_read_up=true;
            }
            if(bit(d.exchange_req_fire,q))exchange[q]=Exchange{event,op,beat,tag,data,strb,deny};
        }
        need(bool(d.bulk_filter_fill_capture)==bulk_fill&&bool(d.bulk_filter_deny_capture)==bulk_reject&&
             bool(d.scalar_filter_deny_capture)==scalar_reject,
             "actual filter branch was not exact selected fill or scoped WRITE denial");
        if(bulk_fill)++fill_capture;
        if(bulk_reject)++denied_bulk;
        if(scalar_reject)++denied_scalar;
    }

    void check_filter_lower() {
        bool fill_req=false,fill_rsp=false;
        for(unsigned q=0;q<2;++q) {
            const unsigned c=q?scalar:writer;
            auto &s=exchange[q];
            if(bit(d.bridge_req_valid,c)) {
                need(s&&!s->deny&&!s->forward&&s->event!=Events&&d.bridge_req_op[c]==s->op&&
                     d.bridge_req_beat[c]==s->beat&&d.bridge_req_tag[c]==s->tag&&
                     unpack<64>(d.bridge_req_data[c])==s->data&&d.bridge_req_strobe[c]==s->strobe,
                     "denied or foreign protected transaction got a real forwarded guard offer");
                if(bit(d.bridge_req_fire,c)) {
                    s->forward=true;
                    if(s->event==FillWR){fill_req=true;fill_wire_req=true;}
                }
            }
            if(bit(d.bridge_rsp_fire,c)) {
                need(s&&s->forward&&s->guard&&!s->paid&&s->event!=Events&&
                     d.bridge_rsp_op[c]==s->op&&d.bridge_rsp_tag[c]==s->tag&&
                     terminal[s->event]&&phy_paid[s->event]&&!bit(d.bridge_rsp_corrected,c)&&
                     bit(d.bridge_rsp_error,c)==media_error(s->event)&&
                     unpack<64>(d.bridge_rsp_data[c])==(s->op==write?Beat{}:value(s->event)),
                     "forwarded filter response did not originate from actual typed native/PHY payment");
                if(s->event==FillWR){fill_rsp=true;fill_wire_rsp=true;fill_wire_clean=!media_error(s->event);}
                s->paid=true;
            }
        }
        need(!d.lease_fill_req_fire||fill_req,"lease observer paid request without actual forwarded fill");
        need(!d.lease_fill_rsp_fire||fill_rsp,"lease observer paid response without actual forwarded fill");
        if(d.lease_fill_req_fire)++fill_observed_req;
        if(d.lease_fill_rsp_fire)++fill_observed_rsp;
    }

    void settle_exchange() {
        for(unsigned q=0;q<2;++q)if(bit(d.exchange_rsp_valid,q)) {
            auto &s=exchange[q];
            need(s&&d.exchange_rsp_op[q]==s->op&&d.exchange_rsp_tag[q]==s->tag&&
                 !bit(d.exchange_rsp_corrected,q)&&
                 bit(d.exchange_rsp_error,q)==(s->deny||media_error(s->event))&&
                 unpack<64>(d.exchange_rsp_data[q])==(s->op==write?Beat{}:value(s->event))&&
                 (s->deny?(!s->forward&&!s->guard&&!s->paid):s->paid),
                 "upstream typed exact response lost original op/tag/error/zero or used fabricated ownership");
            if(bit(d.exchange_rsp_fire,q)) {
                if(q==0){need(wactive.has_value(),"bulk typed response without original AW");ws[*wactive].done=true;}
                else if(s->op==write){need(s_active.has_value(),"scalar typed deny response without AW");ss[*s_active].done=true;}
                else {need(s_read_active,"scalar audit response without AR");s_read_paid=true;}
                s.reset();
            }
        }
    }

    void check_admissions() {
        for(unsigned l=0;l<lanes;++l) {
            const unsigned mask=d.lane_guard_fire[l];
            need(onehot0(mask),"multiple actual admissions on one lane");
            for(unsigned c=0;c<8;++c)if(bit(mask,c)) {
                const unsigned b=d.lane_guard_beat[l][c],op=d.lane_guard_op[l][c],tag=d.lane_guard_tag[l][c];
                if(c>=first_reader&&c<scalar) {
                    const auto slot=c-first_reader;
                    need(active[slot].has_value(),"lane guard accepted an unowned read");
                    const auto j=*active[slot];auto &s=rs[j];unsigned i=s.returned;
                    while(i<s.issued&&s.ticket[i].tag!=tag)++i;
                    need(i<s.issued&&!s.ticket[i].guard&&op==read,"actual lane lost its bulk client/tag");
                    const auto im=media[read_event(j,i)].image;
                    need(l==lane(im)&&b==local(im),"bulk guard misrouted exact striped beat");
                    s.ticket[i].guard=true;
                } else if(c==writer||c==scalar) {
                    auto &s=exchange[c==scalar?1:0];
                    need(s&&s->forward&&!s->deny&&!s->guard&&s->tag==tag&&s->op==op&&
                         l==lane(media[s->event].image)&&b==local(media[s->event].image),
                         "lane guard accepted a denied/foreign filter request or wrong true stripe");
                    s->guard=true;
                } else need(false,"unexpected maintenance demand in scoped fill fixture");
                ++guard_admits;
            }
        }
    }
    bool guard_owns(Event x) const {
        if(x==OtherWR||x==FillWR||x==ScalarRD) {
            const unsigned q=x==ScalarRD?1:0;
            return exchange[q]&&exchange[q]->event==x&&exchange[q]->guard;
        }
        switch(x) {
            case PeerRD:return rs[PeerBulk].ticket[0].guard&&fill_held();
            case Meta0RD:return rs[Meta0Bulk].ticket[0].guard&&released;
            case Meta1RD:return rs[Meta1Bulk].ticket[0].guard&&released;
            case SourceRD:return rs[SourceBulk].ticket[0].guard&&released&&ws[AfterRelease].b;
            default:return false;
        }
    }
"""

CONTROL_TICK = """    void check_span_denied() {
        need(!d.span_take&&!d.span_rsp_valid&&!d.span_busy&&!d.child_run_valid&&!d.child_run_fire&&
             !d.child_rsp_valid&&!d.child_rsp_fire&&!d.patrol_reserve_fire&&!d.scrub_req_valid&&
             !d.scrub_rsp_valid&&!d.scrub_rsp_fire,"unrequested or locally denied span allocated hidden maintenance");
        if(d.span_run_valid) {
            need(!d.span_pool_disjoint&&!d.span_run_ready&&d.span_run_start_addr==source_base&&
                 d.span_run_end_addr==source_end&&d.span_run_max_attempts==1&&d.span_run_tag==0x36,
                 "actual overlapping immutable span was accepted or changed shape");
            if(d.media_open)++overlap_span_hold;
        }
    }
    void offer_overlap() {
        need(!d.span_run_valid,"overlapped span offer was retagged");
        d.span_run_valid=1;d.span_run_start_addr=source_base;d.span_run_end_addr=source_end;
        d.span_run_max_attempts=1;d.span_run_max_lane_cycles=900;d.span_run_gap_cycles=2;d.span_run_tag=0x36;
    }
    void tick() {
        need(cycle<5600,"bounded host fill/guard fixture exhausted");
        d.clk=0;drive_phy();d.eval();
        need(!d.refresh_overdue&&!d.phy_protocol_fault&&!d.guard_protocol_fault&&!d.lane_guard_protocol_fault&&
             !d.router_protocol_fault&&!d.span_protocol_fault&&!d.patrol_protocol_fault&&!d.axi_write_protocol_fault&&
             !d.axi_read_protocol_fault&&!d.axi_read_corrected_pulse&&!d.axi_rmw_corrected_pulse&&!d.scalar_protocol_fault&&
             !d.scalar_guard_read_corrected_pulse&&!d.scalar_guard_write_corrected_pulse&&
             !d.fill_protocol_fault&&!d.exchange_filter_protocol_fault,"unexpected scoped AXI/filter/lease/physical diagnostic");
        check_format();check_span_denied();check_frontier();check_policy();
        need(bool(d.writer_aw_offer)==bool(d.media_open&&d.s_awvalid)&&
             bool(d.writer_w_offer)==bool(d.media_open&&d.s_wvalid)&&
             bool(d.writer_aw_take)==bool(d.s_awvalid&&d.s_awready)&&
             bool(d.writer_w_take)==bool(d.s_wvalid&&d.s_wready)&&
             bool(d.lease_aw_fire)==bool(d.writer_aw_take)&&bool(d.lease_b_fire)==bool(d.s_bvalid&&d.s_bready)&&
             bool(d.scalar_aw_offer)==bool(d.media_open&&d.s64_awvalid)&&
             bool(d.scalar_w_offer)==bool(d.media_open&&d.s64_wvalid)&&
             bool(d.scalar_ar_offer)==bool(d.media_open&&d.s64_arvalid)&&
             bool(d.scalar_aw_take)==bool(d.s64_awvalid&&d.s64_awready)&&
             bool(d.scalar_w_take)==bool(d.s64_wvalid&&d.s64_wready)&&
             bool(d.scalar_ar_take)==bool(d.s64_arvalid&&d.s64_arready),
             "format gates, actual original host edges or passive lease AW/B mux changed");
        if(fill_held()) {
            need(!bit(d.phy_cpl_valid,lane(Source))&&!d.s_bvalid&&!d.fill_source_write_paid&&
                 !d.fill_source_b_paid&&!d.fill_source_prepared&&!d.loan_valid&&backing[Source]==clean[Source],
                 "real held exact fill WRITE advanced memory, original B or external loan early");
            ++fill_wr_hold;
        }
        check_results();book_exchange();check_bulk_bridge();check_filter_lower();
        check_admissions();check_native();check_phy();settle_exchange();
        const bool c_a=d.writer_aw_take,c_w=d.writer_w_take,c_r=d.pair_ar_take;
        const bool c_sa=d.scalar_aw_take,c_sw=d.scalar_w_take,c_sr=d.scalar_ar_take,c_format=d.format_take;
        const bool c_arm=d.fill_arm_valid&&d.fill_arm_ready,c_bind=d.fill_bind_valid&&d.fill_bind_ready,
                   c_rel=d.loan_release_valid&&d.loan_release_ready;
        check_host();
        d.clk=1;d.eval();++cycle;
        d.clk=0;
        if(c_a)d.s_awvalid=0;
        if(c_w)d.s_wvalid=0;
        if(c_r)d.s_arvalid=0;
        if(c_sa)d.s64_awvalid=0;
        if(c_sw)d.s64_wvalid=0;
        if(c_sr)d.s64_arvalid=0;
        if(c_format)d.media_format_valid=0;
        if(c_arm)d.fill_arm_valid=0;
        if(c_bind)d.fill_bind_valid=0;
        if(c_rel)d.loan_release_valid=0;
        d.eval();
    }
    void good_mount() {
        phase="accept exact first correct registered format";
        for(unsigned i=0;i<4;++i)tick();
        d.media_format=rs_format;d.media_format_valid=1;
        until([&]{return d.media_open;},"valid media declaration did not register into P94 mount");
        need(format_count==1&&!d.media_format_fault&&!d.media_format_ready,"correct format did not close its one-shot stage");
    }
    void ensure_idle_media() {
        for(unsigned l=0;l<lanes;++l)need(!live[l],"unpaid per-lane physical flight");
        for(unsigned q=0;q<2;++q)need(!exchange[q],"unpaid upstream exchange owner");
        need(!d.bridge_req_valid&&!d.bridge_rsp_valid&&!d.exchange_req_valid&&!d.exchange_rsp_valid&&
             d.bulk_filter_idle&&d.scalar_filter_idle,"physical or filter path did not actually quiesce");
    }
"""

CASES = """    void mounted() {
        good_mount();
        phase="unarmed source denied, actual unrelated old same-ID WR/B over a fresh arm";
        deny_bulk(Unarmed);
        submit(Unrelated);until([&]{return d.s_bvalid;},"real unrelated same-ID physical WRITE did not produce old B");
        need(terminal[OtherWR]&&phy_paid[OtherWR]&&backing[Outside]==outside_code&&!d.fill_lease_active&&d.s_bid==fill_awid,
             "old B was not from an independent full paid physical write before real arm");
        offer_arm(epoch);
        until([&]{return lease_owner==epoch;},"true arm did not accept while old unrelated B remained held");
        offer_bind();
        for(unsigned i=0;i<8;++i)tick();
        take_b(Unrelated);
        need(old_b_after_arm==1&&!d.fill_source_b_paid&&!d.fill_source_write_paid&&!d.loan_valid,
             "numeric same-ID old real B was incorrectly minted into a source fill entitlement");
        phase="new exact full-strobe source AW/WRITE, actual PHY hold with real independent peer and refresh";
        submit(Fill);
        until([&]{return fill_held();},"qualified fill did not actually owe a matching physical WRITE token");
        launch(PeerBulk);until([&]{return rs[PeerBulk].slot.has_value();},"true independent peer AR did not accept");
        for(unsigned i=0;i<9;++i)tick();
        take_R(PeerBulk);
        until([&]{return peer_refs[1]&&peer_refs[2]&&peer_refs[3];},"healthy lanes did not accept real REF while fill WR was owed");
        need(fill_wr_hold>=9&&peer_while_fill==1&&fill_capture==1&&fill_wire_req&&fill_observed_req==1,
             "real fill WRITE, separate peer return or accepted filter/lower reservation was not observed");

        phase="pay clean physical/native c0, keep actual original B held while scalar audit physically reads source";
        release_fill=true;
        until([&]{return d.s_bvalid;},"clean original fill B did not emerge after genuine matching lower response");
        need(fill_wire_clean&&fill_wire_rsp&&terminal[FillWR]&&phy_paid[FillWR]&&backing[Source]==fill_code,
             "literal new source data did not change only on accepted matching clean physical WR");
        begin_scalar_read();
        until([&]{return d.s64_rvalid;},"real scalar physical read did not audit lane1 of filled bytes under original B");
        for(unsigned i=0;i<5;++i)tick();
        d.s64_rready=1;tick();d.s64_rready=0;
        need(s_read_done&&audit_while_b==1&&fill_b_blocked()&&fill_b_hold>=5&&!d.loan_valid&&!d.fill_source_b_paid,
             "genuine scalar audit or held original clean B did not prove separate loan gating");
        take_b(Fill);
        phase="registered loan is immutable under hold; protected metadata, source writes and exact trusted release";
        until([&]{return d.loan_valid;},"actual clean WR and original B did not prepare real downstream loan");
        for(unsigned i=0;i<8;++i)tick();
        deny_bulk(MetaDeny);
        need(d.loan_valid&&loan_hold>=8&&!loans&&d.fill_source_write_paid&&d.fill_source_b_paid,
             "exact stable loan and independent c0 metadata protection did not coexist");
        d.loan_ready=1;tick();d.loan_ready=0;
        need(loans==1&&loan_owned&&!d.loan_valid&&d.fill_lease_active&&!d.fill_arm_ready,
             "loan did not genuinely transfer once or lease auto-released at handoff");
        deny_scalar(ScalarSource);deny_scalar(ScalarMeta);
        need(loans==1&&loan_owned&&d.fill_lease_active&&d.fill_lease_epoch==epoch&&!d.fill_release_fire,
             "active loan disappeared without trusted matching release");
        d.loan_release_epoch=epoch;d.loan_release_valid=1;release_offer=true;
        until([&]{return released;},"separate actual matching release never qualified");
        need(releases==1&&release_edges==1&&!d.fill_lease_active&&!d.fill_source_prepared&&!d.loan_valid,
             "trusted release did not close exactly one old epoch with no residual loan");

        phase="old source permission cannot return; actual new complete sentinels verified";
        deny_bulk(AfterRelease);
        for(const auto j:{Meta0Bulk,Meta1Bulk,SourceBulk}) {
            launch(j);until([&]{return rs[j].slot.has_value();},"fresh physical sentinel read did not allocate reader");
            take_R(j);
        }
        need(d.axi_read_drained&&!owned()&&backing[Source]==fill_code&&backing[Outside]==outside_code&&
             backing[MetaLo]==clean[MetaLo]&&backing[MetaHi]==clean[MetaHi]&&backing[Peer]==clean[Peer],
             "fresh physical readbacks or retained exact protected backing disagree");
        d.fill_arm_epoch=epoch;for(unsigned i=0;i<3;++i)tick();
        need(!d.fill_arm_valid&&!d.fill_arm_ready,"stale epoch was advertised reusable after true release");
        offer_arm(next_epoch);until([&]{return lease_owner==next_epoch;},"strictly newer arm did not really reuse released engine");
        phase="mounted overlapping span is truly offered and never owns maintenance debt";
        offer_overlap();
        for(unsigned i=0;i<12;++i)tick();
        ensure_idle_media();
        need(format_count==1&&arms==2&&newer_arm==1&&loans==1&&releases==1&&release_edges==1&&
             bulk_aw==5&&bulk_w==5&&bulk_b==5&&bulk_ar==4&&bulk_r==4&&sc_aw==2&&sc_w==2&&sc_b==2&&sc_ar==1&&sc_r==1&&
             lower_bulk==4&&guard_admits==7&&native_terms==Events&&rd==5&&wr==2&&phy_terms==Events&&!phy_errors&&
             denied_bulk==3&&denied_scalar==2&&fill_capture==1&&fill_observed_req==1&&fill_observed_rsp==1&&
             old_b_after_arm==1&&fill_wr_hold>=9&&fill_b_hold>=5&&loan_hold>=8&&peer_while_fill==1&&audit_while_b==1&&
             overlap_span_hold==12&&d.span_run_valid&&!d.span_run_ready&&!d.span_pool_disjoint&&
             d.fill_lease_epoch==next_epoch&&!d.fill_source_write_paid&&!d.fill_source_b_paid&&!d.loan_valid&&cursor==lane_len,
             "physical/native/guard/filter/host and exact loan accounting did not all reconcile");
        for(unsigned x=0;x<Events;++x)need(cas[x]&&phy_paid[x]&&terminal[x],"required actual media operation did not pay");
        std::cout<<"PASS hbm3e_axi_banked_guarded_rs_span_u64_fill_mounted checks="<<checks<<" cycles="<<cycle
                 <<" format_accepts="<<format_count<<" arms="<<arms<<" loans="<<loans<<" release_takes="<<releases
                 <<" release_edges="<<release_edges<<" newer_arm="<<newer_arm
                 <<" bulk_aw="<<bulk_aw<<" bulk_w="<<bulk_w<<" bulk_b="<<bulk_b<<" bulk_ar="<<bulk_ar<<" bulk_r="<<bulk_r
                 <<" scalar_aw="<<sc_aw<<" scalar_w="<<sc_w<<" scalar_b="<<sc_b<<" scalar_ar="<<sc_ar<<" scalar_r="<<sc_r
                 <<" fill_capture="<<fill_capture<<" fill_req="<<fill_observed_req<<" fill_rsp="<<fill_observed_rsp
                 <<" bulk_denied="<<denied_bulk<<" scalar_denied="<<denied_scalar
                 <<" old_b_after_arm="<<old_b_after_arm<<" fill_wr_hold="<<fill_wr_hold<<" fill_b_hold="<<fill_b_hold
                 <<" loan_hold="<<loan_hold<<" peer_while_fill="<<peer_while_fill<<" audit_while_b="<<audit_while_b
                 <<" overlap_span_hold="<<overlap_span_hold<<" guard_admits="<<guard_admits
                 <<" phy_reads="<<rd<<" phy_writes="<<wr<<" phy_returns="<<phy_terms<<" native_returns="<<native_terms
                 <<" peer1_ref="<<peer_refs[1]<<" peer2_ref="<<peer_refs[2]<<" peer3_ref="<<peer_refs[3]<<'\\n';
    }

    void zero_mode() {
        good_mount();
        phase="exact source AW genuinely accepted before arm; held W is not retroactively authorized";
        begin_aw(Prearm);
        until([&]{return ws[Prearm].aw;},"exact matching-ID source AW was not genuinely accepted unarmed");
        need(!lease_owner&&!ws[Prearm].w,"older source AW lacked independent before-arm age");
        offer_arm(epoch);until([&]{return lease_owner==epoch;},"new arm did not accept with preexisting true AW owner");
        offer_bind();
        for(unsigned i=0;i<8;++i)tick();
        need(!d.lease_permit_source_fill&&!d.fill_source_b_paid&&!d.loan_valid,"pre-arm AW became eligible without a new AW");
        begin_w(Prearm);take_b(Prearm);
        need(prearm_b_after_arm==1&&denied_bulk==1&&!d.fill_source_b_paid&&!d.fill_quarantined&&
             ws[Prearm].up&&ws[Prearm].done&&!ws[Noop].aw,"real pre-arm source local deny incorrectly spent new arm");

        phase="new true exact post-arm zero-strobe W: same-ID local OKAY B is not source credit";
        submit(Noop);
        until([&]{return d.s_bvalid;},"frozen genuine zero-strobe W did not report local OKAY B");
        for(unsigned i=0;i<8;++i)tick();
        need(!d.fill_source_b_paid&&!d.fill_source_write_paid&&!d.loan_valid&&d.s_bid==fill_awid&&d.s_bresp==okay&&
             !ws[Noop].up&&d.bulk_filter_idle,"zero strobe was not an actual nonmedia original B");
        take_b(Noop);
        for(unsigned i=0;i<10;++i)tick();
        ensure_idle_media();
        need(arms==1&&bulk_aw==2&&bulk_w==2&&bulk_b==2&&denied_bulk==1&&prearm_b_after_arm==1&&
             !fill_capture&&!fill_wire_req&&!fill_wire_rsp&&!fill_observed_req&&!fill_observed_rsp&&
             !guard_admits&&!rd&&!wr&&!phy_terms&&!native_terms&&!loans&&!releases&&d.fill_lease_active&&
             d.fill_quarantined&&d.fill_source_b_paid&&!d.fill_source_write_paid&&!d.fill_source_prepared&&
             d.fill_status==no_write&&d.fill_bind_valid&&!d.fill_bind_ready&&!d.loan_valid&&backing==clean,
             "real zero/no-op B minted credit, old AW reused it, or a media access escaped");
        std::cout<<"PASS hbm3e_axi_banked_guarded_rs_span_u64_fill_zero_strobe checks="<<checks<<" cycles="<<cycle
                 <<" arms="<<arms<<" bulk_aw="<<bulk_aw<<" bulk_w="<<bulk_w<<" bulk_b="<<bulk_b
                 <<" prearm_b_after_arm="<<prearm_b_after_arm<<" bulk_denied="<<denied_bulk
                 <<" fill_status="<<unsigned(d.fill_status)<<" write_paid="<<unsigned(d.fill_source_write_paid)
                 <<" b_paid="<<unsigned(d.fill_source_b_paid)<<" loans="<<loans
                 <<" guard_admits="<<guard_admits<<" phy_reads="<<rd<<" phy_writes="<<wr<<'\\n';
    }

    void media_mode() {
        good_mount();
        phase="matched real physical fill WRITE error and original B SLVERR park clean authorization";
        offer_arm(epoch);until([&]{return lease_owner==epoch;},"real error mode arm unavailable");
        offer_bind();submit(Fill);
        until([&]{return fill_held();},"real matched error mode did not book actual physical WRITE");
        for(unsigned i=0;i<12;++i)tick();
        release_fill=true;
        until([&]{return d.s_bvalid;},"actual matched physical error did not reach original AXI write");
        for(unsigned i=0;i<8;++i)tick();
        need(d.s_bresp==slverr&&d.s_bid==fill_awid&&d.fill_status==media_failure&&
             !d.fill_source_b_paid&&!d.fill_source_write_paid&&!d.loan_valid&&terminal[FillWR]&&phy_errors==1,
             "matched failed physical WR did not independently leave exact B unpaid and loan closed");
        take_b(Fill);
        for(unsigned i=0;i<10;++i)tick();
        ensure_idle_media();
        need(arms==1&&bulk_aw==1&&bulk_w==1&&bulk_b==1&&fill_capture==1&&fill_observed_req==1&&fill_observed_rsp==1&&
             fill_wire_req&&fill_wire_rsp&&!fill_wire_clean&&guard_admits==1&&!rd&&wr==1&&phy_terms==1&&native_terms==1&&
             !loans&&!releases&&fill_wr_hold>=12&&fill_b_hold>=8&&d.fill_lease_active&&d.fill_quarantined&&
             d.fill_status==media_failure&&d.fill_source_b_paid&&!d.fill_source_write_paid&&!d.fill_source_prepared&&
             d.fill_bind_valid&&!d.fill_bind_ready&&!d.loan_valid&&backing==clean,
             "failed matched WR or distinct original B allowed a false loan or changed controlled failed backing");
        std::cout<<"PASS hbm3e_axi_banked_guarded_rs_span_u64_fill_fill_media_error checks="<<checks<<" cycles="<<cycle
                 <<" arms="<<arms<<" bulk_aw="<<bulk_aw<<" bulk_w="<<bulk_w<<" bulk_b="<<bulk_b
                 <<" fill_capture="<<fill_capture<<" fill_req="<<fill_observed_req<<" fill_rsp="<<fill_observed_rsp
                 <<" fill_status="<<unsigned(d.fill_status)<<" write_paid="<<unsigned(d.fill_source_write_paid)
                 <<" b_paid="<<unsigned(d.fill_source_b_paid)<<" loans="<<loans
                 <<" fill_wr_hold="<<fill_wr_hold<<" fill_b_hold="<<fill_b_hold
                 <<" guard_admits="<<guard_admits<<" phy_reads="<<rd<<" phy_writes="<<wr<<" phy_errors="<<phy_errors<<'\\n';
    }

    void wrong_mode() {
        phase="wrong first format; true pre-AW scalar W and held real AXI/arm/use/maintenance offers";
        begin_scalar_w(ScalarSource);
        for(unsigned i=0;i<4;++i)tick();
        need(closed_early_w==4&&!d.scalar_w_buffer_valid&&!d.s64_awvalid,"cold unowned scalar W was not truly offered alone");
        begin_scalar_aw(ScalarSource);begin_scalar_read();begin_aw(Fill);begin_w(Fill);launch(PeerBulk);
        offer_arm(epoch);offer_bind();offer_overlap();
        d.s_bready=d.s_rready=d.s64_bready=d.s64_rready=d.loan_ready=d.span_rsp_ready=1;
        for(unsigned i=0;i<7;++i)tick();
        d.media_format=0;d.media_format_valid=1;
        until([&]{return d.media_format_fault;},"wrong first actual format did not latch unique failure");
        d.media_format=rs_format;d.media_format_valid=1;
        until([&]{return closed_refs[0]&&closed_refs[1]&&closed_refs[2]&&closed_refs[3];},
              "wrong first blocked actual REF on a physical lane");
        for(unsigned i=0;i<8;++i)tick();
        ensure_idle_media();
        need(format_count==1&&d.media_format_valid&&d.media_format==rs_format&&d.media_format_fault&&
             d.s_awvalid&&d.s_wvalid&&d.s_arvalid&&d.s64_awvalid&&d.s64_wvalid&&d.s64_arvalid&&
             d.fill_arm_valid&&d.fill_bind_valid&&d.span_run_valid&&!d.fill_arm_ready&&!d.fill_bind_ready&&!d.loan_valid&&
             !arms&&!loans&&!releases&&!bulk_aw&&!bulk_w&&!bulk_b&&!bulk_ar&&!bulk_r&&!sc_aw&&!sc_w&&!sc_b&&!sc_ar&&!sc_r&&
             !denied_bulk&&!denied_scalar&&!fill_capture&&!guard_admits&&!rd&&!wr&&!phy_terms&&!native_terms&&backing==clean,
             "wrong-first spent or withdrew a real held offer, captured hidden arm/guard work, or changed backing");
        std::cout<<"PASS hbm3e_axi_banked_guarded_rs_span_u64_fill_wrong_first checks="<<checks<<" cycles="<<cycle
                 <<" format_accepts="<<format_count<<" arms="<<arms<<" loans="<<loans<<" closed_early_w="<<closed_early_w
                 <<" guard_admits="<<guard_admits<<" phy_reads="<<rd<<" phy_writes="<<wr
                 <<" closed_ref0="<<closed_refs[0]<<" closed_ref1="<<closed_refs[1]
                 <<" closed_ref2="<<closed_refs[2]<<" closed_ref3="<<closed_refs[3]<<'\\n';
        // Hold every denied real tuple through process exit.
    }

public:
    explicit Bench(Mode which):mode(which) {}
    void run() {
        seed();reset();
        switch(mode) {
            case Mounted:mounted();break;
            case Zero:zero_mode();break;
            case MediaFail:media_mode();break;
            case Wrong:wrong_mode();break;
        }
        d.final();
    }
};
} // namespace

int main(int argc,char** argv) {
    Mode mode=Mounted;
    if(argc==2) {
        const std::string opt(argv[1]);
        if(opt=="--zero-strobe")mode=Zero;
        else if(opt=="--fill-media-error")mode=MediaFail;
        else if(opt=="--wrong-first")mode=Wrong;
        else {std::cerr<<"unknown mode "<<opt<<'\\n';return 2;}
    } else if(argc!=1) {std::cerr<<"usage: "<<argv[0]<<" [--zero-strobe|--fill-media-error|--wrong-first]\\n";return 2;}
    Verilated::commandArgs(argc,argv);
    try {Bench b(mode);b.run();return 0;}
    catch(const std::exception& e){
        std::cerr<<"FAIL hbm3e_axi_banked_guarded_rs_span_u64_fill_top "<<e.what()<<'\\n';return 1;
    }
}
"""


def project(source: bytes) -> bytes:
    if hashlib.sha256(source).hexdigest() != INPUT_SHA256:
        raise ValueError("expected exact previously executed P94 C++ fixture")
    t=source.decode("utf-8",errors="strict")
    head=t[:t.index("constexpr unsigned lanes=4")]
    head=swap(head,"Vtb_hbm3e_axi_banked_guarded_rs_span_u64_top.h","Vtb_hbm3e_axi_banked_guarded_rs_span_u64_fill_top.h")
    head=swap(head,"""// True rising-edge pin fires. The dedicated scalar client, both bulk readers,
// the patrol and actual typed PHY terminals are tracked separately.""",
              """// True host/filter/PHY pins and real external loan. This bench neither
// fabricates B nor instantiates or claims a stock accelerator result.""")
    oracle=section(t,"template<class Wide,std::size_t N>","struct RawReceipt {")
    model_types=section(t,"struct Ticket {","struct ScalarWriteState {")
    budget=section(t,"    void need(","    unsigned owned() const")
    reset=section(t,"    void reset() {","    void launch(RDJob j)")
    reset=swap(reset,"        d.foreground_busy_hint=d.span_run_valid=d.span_rsp_ready=0;",
               """        d.fill_arm_valid=d.fill_bind_valid=d.loan_ready=d.loan_release_valid=0;
        d.fill_arm_epoch=d.fill_bind_epoch=d.loan_release_epoch=0;d.fill_arm_awid=0;
        d.foreground_busy_hint=d.span_run_valid=d.span_rsp_ready=0;""")
    bulk_drive=section(t,"    void launch(RDJob j)","    void offer_w64(W64 j)")
    front=section(t,"    RHead expect_head(","    void check_bulk_results()")
    front=swap(front,"media[x].error?slverr:okay,i+1==t.count,media[x].error?Beat{}:value(x)",
               "okay,i+1==t.count,value(x)")
    bulk_lower=section(t,"    void check_bulk_bridge() {","    void check_scalar_bridge() {")
    bulk_lower=swap(bulk_lower,'''        need(!bit(d.bridge_req_valid,writer)&&!bit(d.bridge_rsp_valid,writer),
             "unrequested bulk writer booked lower work");
''',"")
    bulk_lower=swap(bulk_lower,"bit(d.bridge_rsp_error,c)==media[x].error&&","!bit(d.bridge_rsp_error,c)&&")
    bulk_lower=swap(bulk_lower,"==(media[x].error?Beat{}:value(x))","==value(x)")
    native=section(t,"    void check_native() {","    void drive_phy() {")
    native=swap(native,"bit(d.lane_native_rsp_corrected,l)==m.corrected&&bit(d.lane_native_rsp_error,l)==m.error",
                "!bit(d.lane_native_rsp_corrected,l)&&bit(d.lane_native_rsp_error,l)==media_error(x)")
    native=swap(native,"((m.wr||m.error)?Beat{}:value(x))","(m.wr?Beat{}:value(x))")
    native=swap(native,"if(m.wr) need(backing[m.image]==write_code(x)",
                "if(m.wr) need(backing[m.image]==(media_error(x)?clean[m.image]:write_code(x))")
    native=swap(native,"native offer lacked exact owned guard admission or preceded old matching repair terminal",
                "native offer lacked its true forwarded guard debt")
    native=swap(native,"native offer address, direction or repaired/merged bytes differed",
                "native offer address, direction or independent fill write bytes differed")
    phy_drive=section(t,"    void drive_phy() {","    void check_phy() {")
    phy_drive=swap(phy_drive,"if((x==RepairWrite&&!release_repair)||(x==ScalarWrite&&!release_scalar))continue;",
                   "if(x==FillWR&&!release_fill)continue;")
    phy_drive=swap(phy_drive,"            if(media[x].wr)d.phy_cpl_write|=1u<<l;",
                   "            if(media_error(x))d.phy_cpl_error|=1u<<l;\n"
                   "            if(media[x].wr)d.phy_cpl_write|=1u<<l;")
    phy=section(t,"    void check_phy() {","    RawReceipt raw_child(")
    phy=swap(phy,section(phy,"                    if(x==PeerRead)","                    f.token="),
             """                    if(x==PeerRD)need(fill_held(),"actual peer CAS did not overlap genuine fill PHY debt");
                    if(x==ScalarRD)need(fill_b_blocked()&&backing[Source]==fill_code,"scalar audit lacked paid host fill and held B");
                    if(m.wr)need(backing[m.image]==clean[m.image],"modeled host WRITE committed before its actual ACK");
""")
    phy=swap(phy,"                        if(d.media_format_fault&&!d.media_open)++closed_refs[l];",
              """                        if(d.media_format_fault&&!d.media_open)++closed_refs[l];
                        if(l!=lane(Source)&&fill_held())++peer_refs[l];""")
    phy=swap(phy,"&&!bit(d.phy_cpl_error,l)&&","&&bit(d.phy_cpl_error,l)==media_error(x)&&")
    phy=swap(phy,"backing[m.image]==prewrite(x)","backing[m.image]==clean[m.image]")
    phy=swap(phy,"                    backing[m.image]=f.bytes;",
             "                    if(media_error(x))++phy_errors;\n                    else backing[m.image]=f.bytes;")
    closed=section(t,"    void check_closed() {","    void tick() {")
    closed=swap(closed,"             &&!d.bridge_req_valid",
                """             &&!d.fill_arm_ready&&!d.fill_bind_ready&&!d.loan_valid&&!d.loan_release_ready
             &&!d.fill_lease_active&&!d.fill_source_write_paid&&!d.fill_source_b_paid&&!d.fill_source_prepared
             &&!d.exchange_req_valid&&!d.exchange_rsp_valid&&!d.lease_fill_req_fire&&!d.lease_fill_rsp_fire
             &&!d.bridge_req_valid""")
    closed=swap(closed,"        if(span.offered)++cold_span_hold;\n        if(d.s64_wvalid&&!d.s64_awvalid)++cold_w_hold;",
                "        if(d.s64_wvalid&&!d.s64_awvalid)++closed_early_w;")
    closed=swap(closed,"!wrong_case","mode!=Wrong")
    closed=swap(closed,"&&wrong_case","&&mode==Wrong")
    closed=swap(closed,"(wrong_case?0u:rs_format)&&d.span_run_valid&&span.offered&&",
                "(mode==Wrong?0u:rs_format)&&")
    closed=swap(closed,"++format_count;format_cycle=cycle;","++format_count;")
    exchange=swap(EXCHANGE,'        need(!d.lease_fill_req_fire||fill_req,"lease observer paid request without actual forwarded fill");',
                  '        need(!d.lease_fill_req_fire||bit(d.bridge_req_fire,writer),"lease observer saw a request without actual forwarded c0");')
    exchange=swap(exchange,'        need(!d.lease_fill_rsp_fire||fill_rsp,"lease observer paid response without actual forwarded fill");',
                  '        need(!d.lease_fill_rsp_fire||bit(d.bridge_rsp_fire,writer),"lease observer saw a response without actual forwarded c0");')
    exchange=swap(exchange,"        if(d.lease_fill_req_fire)++fill_observed_req;",
                  "        if(d.lease_fill_req_fire&&fill_req)++fill_observed_req;")
    exchange=swap(exchange,"        if(d.lease_fill_rsp_fire)++fill_observed_rsp;",
                  "        if(d.lease_fill_rsp_fire&&fill_rsp)++fill_observed_rsp;")
    b="".join((head,GEOM,oracle,model_types,STATE,budget,MODEL,reset,bulk_drive,DRIVE,front,
               HOST,POLICY,bulk_lower,exchange,native,phy_drive,phy,closed,CONTROL_TICK,CASES))
    return b.encode("utf-8")


def derive(source: bytes) -> bytes:
    b=project(source)
    if hashlib.sha256(b).hexdigest()!=OUTPUT_SHA256:
        raise ValueError("P95 projected fixture differs from its sealed receipt")
    return b


def main() -> int:
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("p94_cpp",type=Path)
    p.add_argument("out_dir",nargs="?",type=Path,help="fresh output directory")
    p.add_argument("--check",action="store_true",help="validate without writing")
    a=p.parse_args()
    if a.check==(a.out_dir is not None):
        p.error("set exactly one of a fresh output directory or --check")
    b=derive(a.p94_cpp.read_bytes())
    if not a.check:
        a.out_dir.mkdir(exist_ok=False)
        with (a.out_dir/OUTPUT_NAME).open("xb") as f:f.write(b)
    print(f"{OUTPUT_SHA256} {len(b)} {OUTPUT_NAME}")
    return 0


if __name__=="__main__":
    raise SystemExit(main())

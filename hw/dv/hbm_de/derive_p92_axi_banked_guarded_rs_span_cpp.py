#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project exact P90 AXI and P91 span fixture ledgers into one pin-level test."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

P90_SHA256 = "6d26b59d63c4cf82219fabb1f9683f1e40d99e65be35746e9a252db723d85522"
P91_SHA256 = "f61d54a1e187fbb6517fac2a1b1bcceddd2f30f90e4fc82ecc7ad1b1784c7814"
OUTPUT_NAME = "tb_hbm3e_axi_banked_guarded_rs_span_top.cpp"
OUTPUT_SHA256 = "d5c973bcd6d1742d92534af9d9cee0104f891e6e130647685953324788dd1ec5"


def exact(source: bytes, sha: str, role: str) -> str:
    if hashlib.sha256(source).hexdigest() != sha:
        raise ValueError(f"expected exact {role} C++ fixture bytes")
    return source.decode("utf-8", errors="strict")


def swap(t: str, old: str, new: str, count: int = 1) -> str:
    if t.count(old) != count:
        raise ValueError(f"unexpected P92 fixture splice: {old.splitlines()[0]!r}")
    return t.replace(old, new, count)


def between(t: str, start: str, end: str) -> str:
    if t.count(start) != 1 or t.count(end) != 1:
        raise ValueError(f"unexpected P92 fixture range {start!r}, {end!r}")
    first, last = t.index(start), t.index(end)
    if first >= last:
        raise ValueError(f"reversed P92 fixture range {start!r}, {end!r}")
    return t[first:last]


GEOMETRY = """constexpr unsigned lanes=4, reader=1, writer=0, first_patrol=2;
constexpr unsigned repair_lane=1, clean_lane=2, ue_lane=3, span_tag=0xa6, rs_format=1;
constexpr unsigned span_mask=(1u<<repair_lane)|(1u<<clean_lane)|(1u<<ue_lane);
constexpr unsigned peer_mask=(1u<<clean_lane)|(1u<<ue_lane);
constexpr unsigned span_cap=3, span_lane_cycles=1200, span_gap=2;
constexpr Addr base=0x80004000ULL, y_addr=0xa2136400ULL;
constexpr Addr span_start=base+64, span_end=base+256;
constexpr Addr bad_start=0xffffffc0ULL, bad_end=0x100000040ULL;
constexpr std::uint64_t patch_mask=0x8140002080030201ULL;
constexpr unsigned okay=0, slverr=2, read=0, write=1, scrub=2, media_error=5, port_media_error=4;
enum Image { X, P, Q, Y, Images };
constexpr std::array<Addr,Images> address{base+64,base+128,base+192,y_addr};
constexpr unsigned lane(Image i) {return unsigned((address[i]>>6)&3);}
constexpr unsigned local(Image i) {return unsigned(address[i]>>8);}
constexpr unsigned lane_addr(Image i) {return local(i)*64;}
constexpr bool bit(std::uint64_t m,unsigned i) {return (m>>i)&1;}
constexpr std::array<Image,lanes> lane_image{Y,X,P,Q};
static_assert(lane(X)==repair_lane && lane(P)==clean_lane && lane(Q)==ue_lane && lane(Y)==0);
static_assert(local(X)==local(P) && local(P)==local(Q) && local(Y)!=local(X));
static_assert(span_start==address[X] && span_end==address[Q]+64 && span_mask==0xe &&
              (bad_start>>6)+2==(bad_end>>6) && bad_end>(1ULL<<32) && lane_addr(X)==0x20001000);
static_assert(patch_mask!=0 && patch_mask!=~std::uint64_t(0));
enum RDJob { Burst, PostB, Reads };
enum WRJob { Patch, Writes };
struct Tx {Addr addr; unsigned id, count, status;};
constexpr std::array<Tx,Reads> rtx{{{address[X],0x93,3,okay},{address[Y],0x47,1,okay}}};
constexpr std::array<Tx,Writes> wtx{{{address[Y],0x35,1,okay}}};
enum Event { ScrubRD, RepairWR, XRead, PScrub, PRead, QScrub, QRead, YOld, YWR, YRead, Events };
struct Media {Image image; bool wr, corrected, error;};
constexpr std::array<Media,Events> media{{
    {X,false,true,false},{X,true,false,false},{X,false,false,false},
    {P,false,false,false},{P,false,false,false},{Q,false,false,true},{Q,false,false,true},
    {Y,false,true,false},{Y,true,false,false},{Y,false,false,false}
}};
constexpr std::array<Event,3> read_cas{XRead,PRead,QRead};
constexpr std::array<Event,lanes> scrub_terminal{Events,RepairWR,PScrub,QScrub};
constexpr std::array<std::array<Event,3>,lanes> lane_order{{
    {YOld,YWR,YRead},{ScrubRD,RepairWR,XRead},{PScrub,PRead,Events},{QScrub,QRead,Events}
}};
constexpr std::array<unsigned,lanes> lane_len{3,3,2,2};
"""

SPAN_STATE = """    struct SpanLane {
        bool reserved=false, scrub_paid=false;
        std::optional<unsigned> escrow_tag, guard_tag;
        unsigned escrow_cycle=0;
    };
    std::array<SpanLane,lanes> span_lane{};
    struct SpanState {
        bool offered=false, active=false, paid=false;
        unsigned launched=0, received=0, last_child_cycle=0;
        std::array<RawReceipt,lanes> receipt{};
        std::optional<OuterReceipt> held;
    } span;
    bool release_repair=false,release_y=false,release_span_ue=false,watch_join=false,held_r=false,held_b=false;
"""

CHECK_SPAN = """    bool span_blocked() const {return d.span_rsp_valid&&!d.span_rsp_ready;}
    void check_span_receipt() {
        if(span.held) need(d.span_rsp_valid,"backpressured global span result was withdrawn");
        if(!span.active) {
            need(!d.span_busy&&!d.span_rsp_valid,"span reported an unowned busy state or result");
            return;
        }
        need(d.span_busy&&!d.span_run_ready&&d.span_rsp_launch_mask==span.launched&&
             d.span_rsp_receipt_mask==span.received,"global span busy/launch/receipt did not reflect the exact real owners");
        if(span.received!=span_mask)
            need(!d.span_rsp_valid,"global span returned before every real selected lane receipt");
        if(watch_join) {
            need(repair_held()&&!bit(d.phy_cpl_valid,repair_lane)&&!terminal[RepairWR]&&
                 span.received==peer_mask&&projected_lane(0)==RawReceipt{}&&projected_lane(repair_lane)==RawReceipt{}&&
                 projected_lane(clean_lane)==span.receipt[clean_lane]&&projected_lane(ue_lane)==span.receipt[ue_lane]&&
                 !d.span_rsp_valid&&backing[X]==initial[X],
                 "paid peer clean/UE receipts, exact failed stripe or actual unpaid repair debt lost before join");
            ++join_hold;
        }
        if(!d.span_rsp_valid) return;
        const OuterReceipt raw{
            d.span_rsp_tag,d.span_rsp_status,d.span_rsp_start_addr,d.span_rsp_end_addr,d.span_rsp_plan_end_addr,
            d.span_rsp_target_mask,d.span_rsp_launch_mask,d.span_rsp_receipt_mask,
            d.span_rsp_total_attempted,d.span_rsp_total_clean,d.span_rsp_total_repaired,
            {projected_lane(0),projected_lane(1),projected_lane(2),projected_lane(3)}
        };
        need(!span.paid&&span.launched==span_mask&&span.received==span_mask&&span.last_child_cycle<cycle&&
             phy_paid[RepairWR]&&terminal[RepairWR]&&backing[X]==clean[X]&&
             raw.tag==span_tag&&raw.status==media_error&&raw.start==span_start&&raw.end==span_end&&
             raw.plan_end==span_end&&raw.target==span_mask&&raw.launch==span_mask&&raw.received==span_mask&&
             raw.attempted==3&&raw.clean==1&&raw.repaired==1&&raw.lane==span.receipt,
             "global span did not preserve exact child tags, paid repair, address plan, masks, status or raw counts");
        if(span.held) need(raw==*span.held,"held exact global span receipt mutated with a separate live AXI domain");
        if(d.span_rsp_ready) {
            need(d.axi_read_drained&&!active_r&&span.held&&held_new_ar==1&&held_span_r==4,
                 "global receipt was paid before demonstrated independent AXI acceptance/ordered consumption");
            span.active=false;span.paid=true;span.held.reset();++span_results;
        } else {
            span.held=raw;++span_hold;
        }
    }
    void check_span_lanes() {
        need(!(d.child_run_fire&~d.child_run_valid)&&d.child_rsp_fire==d.child_rsp_valid&&
             !(d.scrub_rsp_fire&~d.scrub_rsp_valid),"actual child or SCRUB receipt was fabricated or refused");
        for(unsigned l=0;l<lanes;++l) {
            auto &s=span_lane[l];
            const auto i=lane_image[l];
            const bool repair=l==repair_lane,failed=l==ue_lane;
            if(bit(d.child_run_valid,l)) {
                need(span.active&&bit(span_mask,l)&&!bit(span.launched,l)&&
                     d.child_run_tag[l]==span_tag&&d.child_run_start[l]==lane_addr(i)&&
                     d.child_run_end[l]==lane_addr(i)+64&&d.child_run_cap[l]==1&&
                     d.child_run_cycles[l]==span_lane_cycles&&d.child_run_gap[l]==span_gap,
                     "actual child offer lost the accepted span tag, lane-local projection or one-beat quota");
                if(bit(d.child_run_fire,l)){span.launched|=1u<<l;++child_launches;}
            }
            if(bit(d.patrol_reserve_fire,l)) {
                need(span.active&&bit(span.launched,l)&&bit(span_mask,l)&&!s.reserved,
                     "actual patrol reserved before projected launch or in an unrelated lane");
                s.reserved=true;
            }
            if(bit(d.scrub_req_valid,l)) {
                need(span.active&&bit(span.launched,l)&&s.reserved&&!s.escrow_tag&&
                     d.scrub_req_op[l]==scrub&&d.scrub_req_beat[l]==(address[i]>>6)&&bit(d.scrub_req_zero,l),
                     "actual SCRUB escrow lost global stripe, zero operand or a live child owner");
                if(bit(d.scrub_req_ready,l)){
                    s.escrow_tag=unsigned(d.scrub_req_tag[l]);s.escrow_cycle=cycle;++scrub_escrows;
                }
            }
            if(bit(d.scrub_rsp_valid,l)) {
                const auto x=scrub_terminal[l];
                need(span.active&&bit(span_mask,l)&&s.guard_tag&&x!=Events&&!s.scrub_paid&&
                     s.guard_tag==unsigned(d.scrub_rsp_tag[l])&&terminal[x]&&phy_paid[x]&&
                     d.scrub_rsp_op[l]==scrub&&bit(d.scrub_rsp_zero,l)&&bit(d.scrub_rsp_corrected,l)==repair&&
                     bit(d.scrub_rsp_error,l)==failed,
                     "actual SCRUB terminal lacked exact guard owner, repair payment or known UE shape");
                if(bit(d.scrub_rsp_fire,l)){s.scrub_paid=true;++scrub_terms;}
            }
            if(bit(d.child_rsp_fire,l)) {
                const auto raw=raw_child(l);
                const unsigned addr=lane_addr(i),cursor=failed?addr:addr+64;
                const RawReceipt expected{failed?media_error:0u,cursor,1,unsigned(l==clean_lane),unsigned(repair),
                                          failed,failed?addr:0u,failed?port_media_error:0u,raw.elapsed};
                need(span.active&&bit(span_mask,l)&&bit(span.launched,l)&&!bit(span.received,l)&&s.scrub_paid&&
                     d.child_rsp_tag[l]==span_tag&&raw.elapsed>0&&raw.elapsed<span_lane_cycles&&raw==expected,
                     "real child handoff lost typed lane status, tag, actual payment, cursor or accounting");
                if(failed)need(repair_held()&&!d.span_rsp_valid,"known UE child did not get paid during the real repair debt");
                span.received|=1u<<l;span.receipt[l]=raw;span.last_child_cycle=cycle;++child_results;
            }
        }
    }

    void check_span_request() {
        if(!d.span_run_valid) return;
        const auto start=wrong_case?bad_start:span_start,end=wrong_case?bad_end:span_end;
        need(span.offered&&!span.active&&!span.paid&&d.span_run_tag==span_tag&&d.span_run_start_addr==start&&
             d.span_run_end_addr==end&&d.span_run_max_attempts==span_cap&&d.span_run_max_lane_cycles==span_lane_cycles&&
             d.span_run_gap_cycles==span_gap,"held span request changed full tuple or reappeared without an owner");
        if(!d.span_take) return;
        need(d.media_open&&format_count==1&&format_cycle<cycle&&!wrong_case&&!span_admits,
             "span was privately booked on the declaration edge, while cold, or more than once");
        span.offered=false;span.active=true;++span_admits;
    }

"""

CLOSED_FORMAT = """    void check_closed() {
        need(!d.s_awready&&!d.s_wready&&!d.s_arready&&!d.s_bvalid&&!d.s_rvalid&&d.axi_read_drained
             &&!d.writer_aw_offer&&!d.writer_w_offer&&!d.reader_ar_offer
             &&!d.writer_aw_take&&!d.writer_w_take&&!d.reader_ar_take&&!d.reader_r_take
             &&!d.bridge_req_valid&&!d.bridge_rsp_valid&&!d.lane_native_req_valid&&!d.lane_native_rsp_valid
             &&!d.span_take&&!d.span_run_ready&&!d.span_rsp_valid&&!d.span_busy
             &&!d.child_run_valid&&!d.child_run_fire&&!d.child_rsp_valid&&!d.child_rsp_fire
             &&!d.patrol_reserve_fire&&!d.scrub_req_valid&&!d.scrub_rsp_valid&&!d.scrub_rsp_fire,
             "closed format leaked a real private AXI/span/child take, guard offer, or invented a result");
        if(span.offered)++cold_span_hold;
        for(unsigned l=0;l<lanes;++l) {
            need(!d.lane_guard_valid[l]&&!d.lane_guard_fire[l],"closed format let a guard client reach a real lane");
            if(bit(d.phy_cmd_valid,l))need(d.phy_cmd_op[l]!=Rd&&d.phy_cmd_op[l]!=Wr,
                                         "closed format emitted a physical demand CAS");
        }
    }
    void check_format() {
        need(d.storage_format==rs_format,"opt-in combined RS wrapper changed direct storage format");
        need(bool(d.media_open)==(format_count==1&&!wrong_case)
             &&bool(d.media_format_fault)==(format_count==1&&wrong_case)
             &&bool(d.media_format_ready)==!format_count,
             "mount changed before/without its exact first format edge or reopened");
        need(bool(d.format_take)==bool(d.media_format_valid&&d.media_format_ready)&&
             bool(d.span_take)==bool(d.span_run_valid&&d.span_run_ready),
             "true registered format or span acceptance disagreed with the public edge");
        if(!d.media_open)check_closed();
        if(d.format_take) {
            need(!format_count&&d.media_format==(wrong_case?0u:rs_format)&&d.span_run_valid&&span.offered&&
                 !d.span_take&&!d.writer_aw_take&&!d.writer_w_take&&!d.reader_ar_take,
                 "first accepted declaration did not keep the simultaneous span/AXI gate closed");
            ++format_count;format_cycle=cycle;
        }
    }
"""

WRONG_FIRST = """    void wrong_mount() {
        phase="wrong first format with held real AXI offers and an upper malformed trusted span";
        launch(Burst);early_w();offer_span();
        need(!aw_offer,"initial AW is already occupied");
        aw_offer=Patch;d.s_awvalid=1;d.s_awaddr=wtx[Patch].addr;d.s_awid=wtx[Patch].id;d.s_awlen=0;
        d.s_bready=1;d.s_rready=1;d.span_rsp_ready=1;
        for(unsigned n=0;n<8;++n)tick();
        d.media_format=0;d.media_format_valid=1;
        until([&]{return d.media_format_fault;},"wrong first format never paid its unique sticky failure");
        d.media_format=rs_format;d.media_format_valid=1;
        until([&]{return closed_refs[0]&&closed_refs[1]&&closed_refs[2]&&closed_refs[3];},
              "wrong format prevented actual accepted REF on every lane");
        for(unsigned n=0;n<8;++n)tick();
        need(format_count==1&&d.media_format_fault&&!d.media_format_ready&&!d.media_open
             &&d.media_format_valid&&d.media_format==rs_format&&d.s_awvalid&&d.s_wvalid&&d.s_arvalid
             &&d.s_awaddr==wtx[Patch].addr&&d.s_awid==wtx[Patch].id&&d.s_awlen==0&&d.s_wlast
             &&d.s_wstrb==patch_mask&&unpack<64>(d.s_wdata)==patch
             &&d.s_araddr==rtx[Burst].addr&&d.s_arid==rtx[Burst].id&&d.s_arlen==2
             &&d.span_run_valid&&d.span_run_tag==span_tag&&d.span_run_start_addr==bad_start
             &&d.span_run_end_addr==bad_end&&d.span_run_max_attempts==span_cap&&cold_span_hold>=17
             &&span.offered&&!span.active&&!span.paid&&!span_admits&&!span_results&&!child_launches&&!child_results
             &&!scrub_escrows&&!scrub_terms&&aw_offer==Patch&&ar_offer==Burst&&!aw_total&&!w_total&&!b_total&&!ar_total&&!r_total
             &&!lower_w&&!lower_r&&!guard_admits&&!rd&&!wr&&!native_terms&&!phy_terms&&backing==initial,
             "wrong first format spent a held real offer, fabricated BAD_SPAN/B/R, or altered modeled storage");
        std::cout<<"PASS hbm3e_axi_banked_guarded_rs_span_wrong_first checks="<<checks<<" cycles="<<cycle
                 <<" format_accepts="<<format_count<<" format_fault="<<unsigned(d.media_format_fault)
                 <<" aw="<<aw_total<<" w="<<w_total<<" ar="<<ar_total<<" b="<<b_total<<" r="<<r_total
                 <<" span_takes="<<span_admits<<" span_results="<<span_results<<" held_malformed="<<cold_span_hold
                 <<" lane_admits="<<guard_admits<<" phy_reads="<<rd<<" phy_writes="<<wr
                 <<" closed_ref0="<<closed_refs[0]<<" closed_ref1="<<closed_refs[1]
                 <<" closed_ref2="<<closed_refs[2]<<" closed_ref3="<<closed_refs[3]<<'\\n';
        // Undelivered format, AW, W, AR and span offers remain stable until this run ends.
    }
"""

MOUNTED = """    void mounted() {
        phase="registered RS1 mount, true global span and held lane1 repair plus lane3 READ";
        offer_span();
        for(unsigned n=0;n<8;++n)tick();
        d.media_format=rs_format;d.media_format_valid=1;
        until([&]{return d.media_open;},"correct media format did not open on the registered edge");
        until([&]{return repair_held()&&owed(QScrub);},
              "genuine span lane1 repair WRITE and lane3 SCRUB READ CAS were not both pending");
        need(span_admits==1&&span.active&&span.launched==span_mask&&terminal[ScrubRD]&&
             rs[Burst].issued==0&&!d.s_rvalid&&!d.span_rsp_valid&&cold_span_hold==9,
             "starting span did not own the initial repair/UE path without early AXI debt");
        phase="actual same-beat AXI read queued; younger AXI read and masked WRITE retire first";
        launch(Burst);early_w();
        for(unsigned n=0;n<6;++n){
            tick();
            need(d.s_wvalid&&d.writer_w_offer&&!d.s_wready&&!d.writer_w_take&&!d.s_bvalid&&!d.s_awvalid&&!w_total,
                 "early W was accepted without its genuine AW owner");
            ++early_w_hold;
        }
        launch(Patch);
        until([&]{return rs[Burst].ticket[1].paid&&owed(YWR);},
              "young clean lane2 AXI read or actual held lane0 masked WRITE did not arrive");
        for(unsigned n=0;n<9;++n)tick();
        release_y=true;
        until([&]{return d.s_bvalid;},"paid actual lane0 masked WRITE did not expose a B");
        for(unsigned n=0;n<7;++n)tick();
        take_B(Patch);
        need(repair_held()&&owed(QScrub)&&span.received==(1u<<clean_lane)&&!d.span_rsp_valid&&
             younger_before_repair==1&&b_before_repair==1&&rmw_correction==1&&
             full_credit>=9&&queued_x>=9&&held_y>=9&&held_q_read>=9&&rs[Burst].issued==2&&
             rs[Burst].ticket[0].guard&&backing[Y]==merged_code&&backing[X]==initial[X],
             "peer R/B, corrected-old WSTRB, accepted same-beat wait or real held younger debt was not observed");

        phase="actual UE child pays, aggregate still waits for its older matching repair terminal";
        release_span_ue=true;
        until([&]{return span.received==peer_mask;},
              "real lane3 RS UE child did not complete while the old repair was withheld");
        watch_join=true;
        for(unsigned n=0;n<12;++n)tick();
        until([&]{return peer_refs[0]&&peer_refs[2]&&peer_refs[3];},
              "healthy peer accepted REF did not overlap the actual lane1 repair debt");
        launch(PostB); // This immutable newer AR may only take after the first AR's ordered RLAST.
        watch_join=false;release_repair=true;
        phase="paid repair, stable joined receipt held while actual AXI completions and a new AR drain";
        until([&]{return d.s_rvalid&&d.span_rsp_valid;},"real repaired head and exact global result did not both surface");
        for(unsigned n=0;n<11;++n)tick();
        need(ar_offer==PostB&&!rs[PostB].opened&&held_head>=11&&span_hold>=11&&span.held&&
             backing[X]==clean[X]&&backing[Q]==initial[Q],
             "held repaired head or joined receipt did not retain its independent owner");
        take_R(Burst);
        until([&]{return active_r==PostB;},"new held post-B AR did not accept during held span result");
        take_R(PostB);
        need(d.span_rsp_valid&&!d.span_rsp_ready&&held_new_ar==1&&held_span_r==4&&ue_r==1&&backing[Y]==merged_code,
             "new AR and four ordered R, including the actual UE, were not paid while the global result stayed held");
        d.span_rsp_ready=1;tick();d.span_rsp_ready=0;
        need(span.paid&&!span.active&&!d.span_rsp_valid&&d.span_run_ready,"exact global aggregate did not pay once into its own sink");
        for(unsigned n=0;n<8;++n)tick();
        need(format_count==1&&d.media_open&&!d.media_format_fault&&!d.media_format_valid
             &&span_admits==1&&span_results==1&&child_launches==3&&child_results==3&&scrub_escrows==3&&scrub_terms==3
             &&join_hold>=12&&span_hold>=11&&cursor==lane_len&&ar_total==2&&r_total==4&&aw_total==1&&w_total==1&&b_total==1
             &&lower_r==4&&lower_w==1&&guard_admits==8&&native_terms==Events&&rd==8&&wr==2&&phy_terms==Events
             &&ue_r==1&&rmw_correction==1&&early_w_hold==6&&held_ar>=11
             &&d.axi_read_drained&&!d.s_rvalid&&!d.s_bvalid&&!d.span_busy&&!d.span_rsp_valid,
             "mounted global/AXI counts, physical rights or final independent drains do not reconcile");
        for(unsigned x=0;x<Events;++x)need(cas[x]&&phy_paid[x]&&terminal[x],"unpaid modeled physical/native event");
        for(unsigned l=0;l<lanes;++l)need(!live[l],"stranded lane-local transport");
        for(unsigned i=0;i<Images;++i)
            need(backing[i]==(i==Y?merged_code:i==Q?initial[Q]:clean[i]),
                 "unexpected rewrite, incomplete exact masked merge, aliased or corrupted backing");
        std::cout<<"PASS hbm3e_axi_banked_guarded_rs_span_mounted checks="<<checks<<" cycles="<<cycle
                 <<" format_accepts="<<format_count<<" aw="<<aw_total<<" w="<<w_total<<" b="<<b_total
                 <<" ar="<<ar_total<<" r="<<r_total<<" lane_admits="<<guard_admits
                 <<" native_returns="<<native_terms<<" phy_reads="<<rd<<" phy_writes="<<wr<<" phy_returns="<<phy_terms
                 <<" span_takes="<<span_admits<<" span_results="<<span_results<<" span_launch="<<span.launched
                 <<" span_receipt="<<span.received<<" child_launches="<<child_launches<<" child_results="<<child_results
                 <<" scrub_escrows="<<scrub_escrows<<" scrub_returns="<<scrub_terms
                 <<" younger_before_repair="<<younger_before_repair<<" b_before_repair="<<b_before_repair
                 <<" accepted_same_beat_wait="<<queued_x<<" full_credit_hold="<<full_credit
                 <<" head_hold="<<held_head<<" next_ar_hold="<<held_ar<<" masked_wr_hold="<<held_y
                 <<" early_w_hold="<<early_w_hold<<" rmw_corrected_pulses="<<rmw_correction<<" ue_r="<<ue_r
                 <<" ue_read_cas_hold="<<held_q_read<<" join_hold="<<join_hold<<" span_hold="<<span_hold
                 <<" new_ar_during_span_hold="<<held_new_ar<<" r_during_span_hold="<<held_span_r
                 <<" peer0_ref="<<peer_refs[0]<<" peer2_ref="<<peer_refs[2]<<" peer3_ref="<<peer_refs[3]<<'\\n';
    }
"""


def project(axi: bytes, span: bytes) -> bytes:
    t = exact(axi, P90_SHA256, "P90")
    p = exact(span, P91_SHA256, "P91")
    t = swap(t, between(t, "#include \"", "#include <algorithm>"),
             '#include "Vtb_hbm3e_axi_banked_guarded_rs_span_top.h"\n#include <verilated.h>\n\n')
    t = swap(t, "Vtb_hbm3e_axi_banked_guarded_rs_patrol_top d;",
             "Vtb_hbm3e_axi_banked_guarded_rs_span_top d;")
    t = swap(t, "FAIL hbm3e_axi_banked_guarded_rs_patrol_top ",
             "FAIL hbm3e_axi_banked_guarded_rs_span_top ")
    t = swap(t, """// This harness samples accepted pins on the rising edge. PHY returns spend
// real CAS debt, guard returns spend real native debt, and only AXI R
// transfers release read credits. Those are deliberately separate ledgers.""",
             """// Samples true pin fires at the rising edge. PHY returns, native ownership,
// ordered AXI R credits and registered span child receipts are separate ledgers.""")
    t = swap(t, between(t, "constexpr unsigned lanes=4", "enum Command"), GEOMETRY)
    oracle = between(t, "// Independent parity oracle:", "struct Ticket").rstrip()
    span_oracle_end = "template<std::size_t N, class Wide>\nvoid pack("
    if oracle != between(p, "// Independent parity oracle:", span_oracle_end).rstrip():
        raise ValueError("the certified P90 and P91 independent RS polynomial witnesses diverged")
    t = swap(t, "struct Ticket {", between(p, "struct RawReceipt {", "struct LocalPlan {") + "struct Ticket {")
    t = swap(t, between(t, "    struct PatrolState {", "    unsigned cycle=0,"), SPAN_STATE)
    t = swap(t, '    const char* phase="reset";',
             """    unsigned format_cycle=0,cold_span_hold=0,span_admits=0,span_results=0,child_launches=0,child_results=0;
    unsigned scrub_escrows=0,scrub_terms=0,join_hold=0,span_hold=0,held_span_r=0,held_new_ar=0,held_q_read=0;
    const char* phase="reset";""")
    t = swap(t, "return j==Burst?read_cas[i]:(j==PostB?YRead:BadRead);",
             "return j==Burst?read_cas[i]:YRead;")
    t = swap(t, "backing[Bad]", "backing[Q]", 3)
    t = swap(t, "clean[Bad]", "clean[Q]")
    t = swap(t, between(t, "        d.foreground_busy_hint=", "        for(unsigned n=0;n<3;++n)"),
             """        d.foreground_busy_hint=d.span_run_valid=d.span_rsp_ready=0;
        d.span_run_start_addr=d.span_run_end_addr=0;
        d.span_run_tag=d.span_run_max_attempts=d.span_run_max_lane_cycles=d.span_run_gap_cycles=0;
        d.phy_cmd_ready=0; d.phy_cpl_valid=d.phy_cpl_error=d.phy_cpl_write=0;
        for(unsigned l=0;l<lanes;++l) {
            d.phy_cpl_token[l]=0; pack(d.phy_cpl_rcode[l],Code{});
        }
""")
    t = swap(t, "const auto i=s.returned; const bool legal=t.status==okay;",
             "const auto i=s.returned; const bool legal=!media[read_event(j,i)].error;")
    t = swap(t, "d.s_rresp==t.status&&", "d.s_rresp==(legal?okay:slverr)&&")
    t = swap(t, """need(s.ticket[i].paid&&terminal[read_event(j,i)]
                 &&(!legal)==media[read_event(j,i)].error,"typed R was published without exact real ordered native payment");""",
             """need(s.ticket[i].paid&&terminal[read_event(j,i)],
                 "typed R was published without exact real ordered native payment");""")
    t = swap(t, "                if(!legal) ++ue_r;",
             """                if(span_blocked())++held_span_r;
                if(!legal) ++ue_r;""")
    t = swap(t, between(t, "                    auto& p=patrol_state[l];", "                ++guard_admits;"),
             """                    auto& s=span_lane[l];
                    need(span.active&&c==first_patrol+l&&bit(span_mask,l)&&bit(span.launched,l)&&
                         s.escrow_tag==tag&&!s.guard_tag&&s.escrow_cycle<cycle&&
                         op==scrub&&b==local(lane_image[l]),
                         "unsolicited SCRUB guard ingress or lost prior exact global escrow and local stripe");
                    s.guard_tag=tag;
                }
""")
    t = swap(t, between(t, "            case ScrubRD:", "            default: return false;"),
             """            case ScrubRD: return span_lane[repair_lane].guard_tag.has_value();
            case RepairWR: return span_lane[repair_lane].guard_tag && terminal[ScrubRD];
            case XRead: return rs[Burst].ticket[0].guard && terminal[RepairWR] && phy_paid[RepairWR];
            case PScrub: return span_lane[clean_lane].guard_tag.has_value();
            case PRead: return rs[Burst].ticket[1].guard && terminal[PScrub] && repair_held();
            case QScrub: return span_lane[ue_lane].guard_tag.has_value();
            case QRead: return rs[Burst].ticket[2].guard && rs[Burst].returned>=1 && terminal[QScrub];
            case YOld: return ws[Patch].ticket.guard;
            case YWR: return ws[Patch].ticket.guard && terminal[YOld];
            case YRead: return rs[PostB].ticket[0].guard && ws[Patch].b_paid && rs[Burst].returned==3 && span_blocked();
""")
    t = swap(t, "if((x==RepairWR&&!release_repair)||(x==YWR&&!release_y)) continue;",
             "if((x==RepairWR&&!release_repair)||(x==YWR&&!release_y)||(x==QScrub&&!release_span_ue)) continue;")
    t = swap(t, "if(x==PRead||x==YOld||x==YWR||x==PeerScrub)", "if(x==PRead||x==YOld||x==YWR)")
    p_observe = between(p, "    RawReceipt raw_child(", "    void scrub_results()").replace("d_.", "d.")
    t = swap(t, between(t, "    void check_patrol() {", "    void check_host_requests()"),
             p_observe + CHECK_SPAN)
    t = swap(t, "rs[j].opened=true; active_r=j; ar_offer.reset(); ++ar_total;",
             """if(span_blocked()&&j==PostB)++held_new_ar;
                rs[j].opened=true; active_r=j; ar_offer.reset(); ++ar_total;""")
    t = swap(t, between(t, "        for(unsigned l=0;l<lanes;++l)if(bit(d.patrol_run_fire,l))",
                        "    void check_closed()"), "    }\n")
    t = swap(t, between(t, "    void check_closed()", "    void tick()"), CLOSED_FORMAT)
    t = swap(t, "&&!d.router_protocol_fault&&!d.patrol_control_fault&&!d.patrol_protocol_fault",
             "&&!d.router_protocol_fault&&!d.span_protocol_fault&&!d.patrol_protocol_fault")
    t = swap(t, """&&bool(d.reader_r_take)==bool(d.s_rvalid&&d.s_rready)
             &&d.patrol_run_fire==(d.patrol_run_valid&d.patrol_run_ready),""",
             """&&bool(d.reader_r_take)==bool(d.s_rvalid&&d.s_rready),""")
    t = swap(t, "                 &&!bit(d.patrol_rsp_valid,repair_lane)&&backing[X]==initial[X],",
             "                 &&!bit(d.child_rsp_valid,repair_lane)&&!d.span_rsp_valid&&backing[X]==initial[X],")
    t = swap(t, "        check_adapter();check_public_results();check_admissions();check_native();check_phy();check_patrol();",
             """        if(owed(QScrub)&&!release_span_ue) {
            need(!bit(d.phy_cpl_valid,ue_lane)&&!bit(d.child_rsp_valid,ue_lane)&&
                 !bit(span.received,ue_lane)&&!d.span_rsp_valid&&backing[Q]==initial[Q],
                 "lane3/group advanced while its true UE-producing READ terminal was physically withheld");
            if(repair_held())++held_q_read;
        }
        check_span_receipt();
        check_adapter();check_public_results();check_admissions();check_native();check_phy();check_span_lanes();""")
    t = swap(t, """        const unsigned clear_pat=d.patrol_run_valid&d.patrol_run_ready;
        check_host_requests();""",
             """        const bool clear_span=d.span_take;
        check_host_requests();check_span_request();""")
    t = swap(t, "        d.patrol_run_valid&=~clear_pat;", "        if(clear_span)d.span_run_valid=0;")
    t = swap(t, between(t, "    void offer_run(", "    void early_w()"),
             """    void offer_span() {
        need(!span.offered&&!span.active&&!span.paid,"span offer in an occupied global owner");
        span.offered=true;d.span_run_valid=1;d.span_run_tag=span_tag;
        d.span_run_start_addr=wrong_case?bad_start:span_start;
        d.span_run_end_addr=wrong_case?bad_end:span_end;
        d.span_run_max_attempts=span_cap;d.span_run_max_lane_cycles=span_lane_cycles;d.span_run_gap_cycles=span_gap;
    }
""")
    t = swap(t, between(t, "    void wrong_mount()", "public:\n    explicit Bench"), WRONG_FIRST + MOUNTED)
    return t.encode("utf-8")


def derive(axi: bytes, span: bytes) -> bytes:
    b = project(axi, span)
    if hashlib.sha256(b).hexdigest() != OUTPUT_SHA256:
        raise ValueError("P92 projected C++ fixture differs from its sealed receipt")
    return b


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("p90_cpp", type=Path)
    parser.add_argument("p91_cpp", type=Path)
    parser.add_argument("out_dir", nargs="?", type=Path, help="fresh directory for one C++ driver")
    parser.add_argument("--check", action="store_true", help="validate without writing")
    a = parser.parse_args()
    if a.check == (a.out_dir is not None):
        parser.error("set exactly one of a fresh output directory or --check")
    b = derive(a.p90_cpp.read_bytes(), a.p91_cpp.read_bytes())
    if not a.check:
        a.out_dir.mkdir(exist_ok=False)
        with (a.out_dir / OUTPUT_NAME).open("xb") as f:
            f.write(b)
    print(f"{OUTPUT_SHA256} {len(b)} {OUTPUT_NAME}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project P135's exact mounted checker onto the opt-in P137 ingress cut.

Physical response, stock order, directory and data bank monitors remain
end-to-end. Accepted core ownership can now precede home transport;
the scoreboards deliberately retire those two independent debts on different
real handshakes. The original P135 C++ and its prior proof are unchanged.
"""

import argparse
import hashlib
import json
from pathlib import Path

SOURCE_SHA = "4411da1513407bc5238ed3de40d347f1f17d4171bc7b617c21004464476001f9"
SOURCE_GIT = "902a294b01b799eee5deddbce091ed1cb4e9118d"
FILENAME = "tb_p2_clean_paired_buffer_guarded_rs_soc_top.cpp"


def digests(raw: bytes) -> tuple[str, str]:
    header = f"blob {len(raw)}\0".encode("ascii")
    return hashlib.sha256(raw).hexdigest(), hashlib.sha1(header + raw).hexdigest()


def project(raw: bytes) -> tuple[bytes, dict]:
    if digests(raw) != (SOURCE_SHA, SOURCE_GIT):
        raise ValueError("input differs from the exact measured P135 mounted C++")
    src = raw.decode("utf-8")
    edits: list[tuple[str, str]] = []

    def swap(before: str, after: str) -> None:
        nonlocal src
        if before == after or src.count(before) != 1:
            raise ValueError(f"nonunique or unchanged P135 source anchor: {before[:120]!r}")
        src = src.replace(before, after, 1)
        edits.append((before, after))

    def section(start: str, end: str, after: str) -> None:
        if src.count(start) != 1 or src.count(end) != 1:
            raise ValueError(f"nonunique P135 section {start!r} through {end!r}")
        lo = src.index(start)
        hi = src.index(end, lo + len(start))
        swap(src[lo:hi], after)

    swap("""// Atomic two-half clean release through the real P2 mesh and stock order,
// with independently observed paired data SRAM and one checked authority row.
#include "Vtb_p2_clean_paired_release_guarded_rs_soc_top.h"
""", """// Accept one different-line request at ingress without borrowing the older
// home transport or its public line fence. Both requests use the real mount.
#include "Vtb_p2_clean_paired_buffer_guarded_rs_soc_top.h"
""")
    swap("    Vtb_p2_clean_paired_release_guarded_rs_soc_top d_;",
         "    Vtb_p2_clean_paired_buffer_guarded_rs_soc_top d_;")
    swap("constexpr Wide A = 0x2000, U = 0x2040, H = 0xffffffc0, FourGiB = UINT64_C(0x100000000);",
         "constexpr Wide A = 0x2000, U = 0x2040, B = 0x2080, H = 0xffffffc0, FourGiB = UINT64_C(0x100000000);")
    swap("""const Beat data_a=pattern(0x29),data_u=pattern(0x69),data_h=pattern(0xc1);
""","""constexpr Wide Different=permission(B,1,1,0), SharedLine=permission(A,1,2,1);
static_assert(Different==0x8251&&SharedLine==0x8076);
static_assert(home(B)==0&&(B>>7)!=(A>>7)&&stripe(B)==2&&dir_set(B)==1&&
              set(B)==1&&bank(B)==1&&bank_row(B)==4);
const Beat data_a=pattern(0x29),data_u=pattern(0x69),data_h=pattern(0xc1),data_b=pattern(0x59);
""")
    swap("enum class Kind { Fill, Hit, WarmAcquire, PairRelease, PairNotReader, BadWideGet, BadUpperPut };\n",
         """enum class Mode { DistinctLine, SameLine };
enum class Kind { Fill, Hit, WarmAcquire, PairRelease, PairNotReader, BadWideGet, BadUpperPut };
""")
    swap("    Intake, Guard, MeshIn, MeshOut, SliceIn, OrderIssue, OrderAlloc,\n",
         "    Intake, BufferCapture, BufferPromote, GuardOffer, Guard, MeshIn, MeshOut, SliceIn, OrderIssue, OrderAlloc,\n")
    swap("    bool external_read() const { return kind==Kind::Fill; }\n",
         """    bool expected_buffer() const { return addr==B; }
    bool external_read() const { return kind==Kind::Fill; }
""")
    swap("    unsigned paired_dir_writes=0, paired_dir_verified=0, partial_release_status=0, local_errors=0;\n",
         """    unsigned paired_dir_writes=0, paired_dir_verified=0, partial_release_status=0, local_errors=0;
    unsigned buffer_captures=0, buffer_promotions=0, pending_samples=0, guarded_offers=0;
    unsigned old_phy_held=0, after_old_eject_block=0;
""")
    swap("    explicit Bench(VerilatedContext& ctx):d_(&ctx),backing_code_{encode(data_a),encode(data_u),encode(data_h)} {\n",
         """    explicit Bench(VerilatedContext& ctx):d_(&ctx),backing_code_{encode(data_a),encode(data_u),encode(data_h),encode(data_b)} {
""")
    swap("             data_a!=data_u&&data_a!=data_h&&data_u!=data_h&&\n",
         "             data_a!=data_u&&data_a!=data_h&&data_u!=data_h&&data_b!=data_a&&data_b!=data_u&&data_b!=data_h&&\n")
    swap("             directory_code(Core0Pair)==DirectoryCode{0x8075,0xe8},\n",
         """             directory_code(Core0Pair)==DirectoryCode{0x8075,0xe8}&&
             directory_code(Different)==DirectoryCode{0x8251,0x3d}&&directory_code(SharedLine)==DirectoryCode{0x8076,0xe4},
""")
    swap("""        }
        d_.reset=0;d_.eval();
    }
    void run();
""","""        }
        b_shadow_=actual_other_meta();
        b_row_=unpack<72>(d_.h0_other_line_codeword);
        need(!b_shadow_.valid&&!b_shadow_.dirty,"reset left the distinct H0 set1 physical metadata live");
        d_.reset=0;d_.eval();
    }
    void run(Mode mode);
""")
    swap("    const std::array<Code,3> backing_code_;\n",
         "    const std::array<Code,4> backing_code_;\n")
    swap("    std::array<Trial*,Ports> offers_{},core_owned_{},slice_owned_{},awaiting_bank_{};\n",
         """    std::array<Trial*,Ports> offers_{},core_owned_{},slice_owned_{},awaiting_bank_{};
    // core_owned_ ends on public pay; slice_owned_ covers first real
    // guarded offer through exact guard-side ejection, not buffer intake.
""")
    swap("    std::array<Meta,Ports> meta_shadow_{};\n",
         """    std::array<Meta,Ports> meta_shadow_{};
    Meta b_shadow_{};
    Code b_row_{};
""")
    swap("""        need(t.external_read()&&(t.addr==A||t.addr==U||t.addr==H),
             "unexpected real media demand outside exact modeled lower/upper/peer fixture");
        return backing_code_[t.addr==A?0u:t.addr==U?1u:2u];
""","""        need(t.external_read()&&(t.addr==A||t.addr==U||t.addr==B||t.addr==H),
             "unexpected real media demand outside the exact independent same-home reference vectors");
        return backing_code_[t.addr==A?0u:t.addr==U?1u:t.addr==H?2u:3u];
""")
    swap("""    template<class F>void until(F f,const char* message) {
""","""    Meta actual_other_meta() const {
        return {d_.h0_other_meta_tag,d_.h0_other_meta_partition,d_.h0_other_meta_valid,
                d_.h0_other_meta_dirty,d_.h0_other_meta_parity};
    }
    template<class F>void until(F f,const char* message) {
""")
    swap("    void core_intake();\n", "    void core_intake();\n    void buffer_edges();\n")
    swap("""    need(d_.core_busy==occupied_cores&&d_.accepted_local_hits==n_.guard,
         "real guarded owner or mesh accounting differs from earlier accepted edges");
""","""    need(d_.core_busy==occupied_cores&&d_.accepted_local_hits==n_.guard,
         "real guarded owner or mesh accounting differs from earlier accepted edges");
    need(actual_other_meta()==b_shadow_&&unpack<72>(d_.h0_other_line_codeword)==b_row_,
         "actual distinct-line set1 shadow mutated without an observed selected real bank write");
""")
    swap("""        if(!bit(d_.req_ready,c)) {
            ++t->refused_hold;
            continue;
        }
""","""        if(!bit(d_.req_ready,c)) {
            need(!bit(d_.buffer_capture,c),"buffer recorded an unaccepted raw core offer");
            ++t->refused_hold;
            continue;
        }
""")
    swap("""        if(t->legal()) {
            need(!slice_owned_[t->h],"fixture's legal request collided with another actual home owner");
            slice_owned_[t->h]=t;
            ++n_.legal;
        } else ++n_.rejected;
""","""        need(bit(d_.buffer_capture,c)==t->expected_buffer(),
             "actual ingress capture used the wrong direct or queued admission cut");
        if(t->legal())++n_.legal;
        else ++n_.rejected;
""")
    section("void Bench::mesh_and_slice() {\n", "    for(unsigned s=0;s<Ports;++s) {\n        if(bit(d_.actual_slice_accept,s))",
"""void Bench::buffer_edges() {
    for(unsigned c=0;c<Ports;++c) {
        auto* t=core_owned_[c];
        const bool pending=t&&prior(*t,BufferCapture)&&!t->seen(BufferPromote);
        const bool capture=bit(d_.buffer_capture,c), promote=bit(d_.buffer_promote,c);
        const bool physical_valid=field<21>(d_.observed_guarded_request[c],658,1)!=0;
        const bool transport=t&&t->legal()&&prior(*t,Intake)&&!t->seen(Eject)&&
            (!t->expected_buffer()||prior(*t,BufferPromote));
        need(bit(d_.buffer_transport_owned,c)==transport,
             "actual guard transport ownership counted pending intake or survived exact old ejection");
        need(bit(d_.buffer_pending,c)==pending&&(!promote||pending)&&!(capture&&promote),
             "actual queued register lifetime disagreed with earlier real core capture/promotion");
        if(capture) {
            need(t&&t->expected_buffer()&&t->seen(Intake)&&t->time[Intake]==n_.cycles&&
                 !pending&&!physical_valid&&!bit(d_.actual_guarded_issue,c)&&
                 slice_owned_[t->h]&&slice_owned_[t->h]->core!=c&&
                 (slice_owned_[t->h]->addr>>7)!=(t->addr>>7)&&owed(*slice_owned_[t->h]),
                 "buffer capture was not a different-line true intake behind the older physical transport");
            mark(*t,BufferCapture);
            ++n_.buffer_captures;
        }
        if(pending) {
            need(t&&words<21>(d_.observed_buffered_request[c])==t->offer&&
                 !physical_valid&&!bit(d_.actual_guarded_issue,c)&&!t->seen(GuardOffer)&&!t->seen(SliceIn)&&
                 !t->seen(StorageCmd)&&!t->seen(P2Req)&&!t->seen(Cas)&&!t->seen(DirCmd),
                 "queued tuple changed or exposed premature guarded VALID, order, memory or authority");
            ++n_.pending_samples;
            if(promote) {
                auto* older=core_owned_[1-c];
                need(older&&older->h==t->h&&(older->addr>>7)!=(t->addr>>7)&&prior(*older,Eject)&&
                     !older->seen(PublicPay)&&!slice_owned_[t->h]&&
                     !bit(d_.actual_core_ejection,older->core)&&!bit(d_.actual_public_payment,older->core),
                     "buffer promoted before an earlier actual older guard-side ejection or waited for old public reuse");
                later(*t,BufferPromote,BufferCapture,"actual promotion lacked separate earlier accepted queued owner");
                ++n_.buffer_promotions;
            }
        }
    }
}
void Bench::mesh_and_slice() {
    need(d_.actual_guarded_issue==d_.actual_mesh_req_in&&d_.actual_mesh_req_out==d_.actual_slice_accept,
         "actual guard/NIU request transfer lost the original real adapter edge");
    // First process all offered packets before any ejection in this sample.
    // A different loop order cannot accidentally clear an older co-edge owner.
    for(unsigned c=0;c<Ports;++c) {
        const auto raw=words<21>(d_.observed_guarded_request[c]);
        const bool valid=field<21>(d_.observed_guarded_request[c],658,1)!=0;
        auto* t=core_owned_[c];
        if(t&&t->seen(GuardOffer)&&!t->seen(Guard))
            need(valid&&raw==t->offer,"original guarded offer withdrew or changed before actual ready");
        if(valid) {
            need(t&&t->legal()&&t->core==c&&prior(*t,Intake)&&!t->seen(Guard)&&
                 raw==t->offer&&bit(d_.actual_saved_home,c)==bool(t->h)&&
                 (!t->expected_buffer()||prior(*t,BufferPromote)),
                 "guarded offer was not the captured complete original tuple after eligible promotion");
            if(!t->seen(GuardOffer)) {
                need(!slice_owned_[t->h],"new same-home guarded VALID overlapped older transport through actual ejection");
                slice_owned_[t->h]=t;
                mark(*t,GuardOffer);
                ++n_.guarded_offers;
            }
            need(slice_owned_[t->h]==t,"existing guarded offer lost original unique home transport");
        }
        if(bit(d_.actual_guarded_issue,c)) {
            need(valid&&t&&t->seen(GuardOffer)&&t->core==c&&slice_owned_[t->h]==t,
                 "actual guard-to-NIU issue differed from retained owned tuple or had no real offer");
            later(*t,Guard,Intake,"guard issued before real original request intake");
            mark(*t,MeshIn);
            ++n_.guard; ++n_.mesh_in; n_.mesh_same_node+=(t->h==c);
        }
    }
    for(unsigned c=0;c<Ports;++c) {
        if(bit(d_.actual_core_ejection,c)) {
            auto* t=core_owned_[c];
            need(t&&t->legal()&&t->core==c&&bit(d_.actual_saved_home,c)==bool(t->h)&&
                 slice_owned_[t->h]==t&&prior(*t,OrderRetire),
                 "actual guarded ejection changed requester/home or did not own the old transport");
            later(*t,Eject,SliceRsp,"actual core ejection preceded original slice response");
            slice_owned_[t->h]=nullptr;
            ++n_.eject;
        }
    }
""")
    swap("""            const auto old=actual_meta(s);
            need(!(old.valid&current.sector_mask)&&(!old.valid||(old.tag==current.addr>>9&&old.part==current.partition)),
                 "clean paired install replaced a live or foreign data sector instead of extending the actual line");
            rows_[s][sector_index(current.addr)]=code;
            meta_shadow_[s]=expected_meta(current.addr,current.partition,old.valid|current.sector_mask);
""","""            const bool distinct_set=current.addr==B;
            const auto old=distinct_set?actual_other_meta():actual_meta(s);
            need((!distinct_set||(s==0&&b==1&&bank_row(current.addr)==4))&&
                 !(old.valid&current.sector_mask)&&(!old.valid||(old.tag==current.addr>>9&&old.part==current.partition)),
                 "actual install replaced a live/foreign sector or aliased the distinct H0 bank/set");
            const auto after=expected_meta(current.addr,current.partition,old.valid|current.sector_mask);
            if(distinct_set) {b_row_=code;b_shadow_=after;}
            else {rows_[s][sector_index(current.addr)]=code;meta_shadow_[s]=after;}
""")
    swap("            if(t->legal()) {need(slice_owned_[t->h]==t,\"public completion consumed the wrong home owner\");slice_owned_[t->h]=nullptr;}\n",
         """            if(t->legal()) {
                const auto* newer=slice_owned_[t->h];
                need(newer!=t&&(!newer||(newer->addr>>7)!=(t->addr>>7)),
                     "public payment still owned home transport or admitted a true same-line replacement early");
            }
""")
    swap("        core_intake();\n        mesh_and_slice();\n","        core_intake();\n        buffer_edges();\n        mesh_and_slice();\n")
    swap("    need(c<Ports&&!offers_[c]&&id<256&&(addr==A||addr==U||addr==H),\n",
         "    need(c<Ports&&!offers_[c]&&id<256&&(addr==A||addr==U||addr==B||addr==H),\n")
    section("void Bench::run() {\n", "} // namespace\n\nint main(", """void Bench::run(Mode mode) {
    const bool distinct=mode==Mode::DistinctLine;
    phase_="real initialized per-home authority opens before original H0 transport";
    const auto reset_b_row=b_row_;
    const auto reset_b_meta=b_shadow_;
    auto& a=offer(1,A,CrossId,Kind::Fill,data_a,0,Low,true);
    for(unsigned i=0;i<Hold;++i){check_closed_offer(a);tick();}
    until([&]{return d_.directory_init_done==3;},"both actual P132 authority directories never completed init");
    check_closed_offer(a);
    choose_format(Rs);
    until([&]{return owed(a);},"old actual H0 physical READ never became genuinely owed");
    const auto old_token=flights_[stripe(A)]->token;
    const auto a_unpaid=[&] {
        return owed(a)&&flights_[stripe(A)]->token==old_token&&!a.release&&
               !bit(d_.phy_cpl_valid,stripe(A))&&core_owned_[1]==&a&&slice_owned_[0]==&a&&
               !a.seen(StorageRsp)&&!a.seen(DirCmd)&&a.ord_slot<2&&
               bit(d_.owner_busy&d_.owner_backing_owed,0);
    };
    const auto captured_row=[&](const Trial& t,Wide expected) {
        return t.dir_way<4&&actual_dir_code(d_.dir_ram_rows[t.h][t.dir_way][dir_set(t.addr)])==directory_code(expected);
    };
    Trial* other=nullptr;
    if(distinct) {
        phase_="actual distinct-line core intake books one retained record under original physical READ debt";
        auto& b=offer(0,B,CrossId,Kind::Fill,data_b,0,Different);
        other=&b;
        until([&]{return b.seen(Intake);},"genuine different-line same-home record did not accept into the idle core slot");
        need(b.seen(BufferCapture)&&b.time[Intake]==b.time[BufferCapture]&&a_unpaid()&&
             b.h==a.h&&b.core!=a.core&&b.packet_id==a.packet_id&&(b.addr>>7)!=(a.addr>>7)&&
             bit(d_.buffer_pending,0)&&core_owned_[0]==&b&&!offers_[0],
             "actual distinct-line acceptance was not a queued original tuple under older transport");
        const auto staged_only=[&] {
            return a_unpaid()&&bit(d_.buffer_pending,0)&&!d_.buffer_promote&&
                   words<21>(d_.observed_buffered_request[0])==b.offer&&words<21>(d_.req_in[0])==ReqBits{}&&
                   !field<21>(d_.observed_guarded_request[0],658,1)&&!b.seen(GuardOffer)&&
                   !b.seen(OrderAlloc)&&!b.seen(Cas)&&!b.seen(DirCmd);
        };
        for(unsigned i=0;i<Hold;++i) {
            need(staged_only(),"queued tuple escaped before old physical pay or depended on live producer bits");
            ++n_.old_phy_held;tick();
        }
        a.release=true;
        phase_="new guarded request follows exact old guard-side eject and proceeds under old public hold";
        until([&]{return a.held.has_value();},"older original public result did not reach genuine independent hold");
        const auto old_public=*a.held;
        need(prior(a,PhyPay)&&prior(a,OrderRetire)&&prior(a,Eject)&&!a.seen(PublicPay)&&
             captured_row(a,Low)&&unpack<72>(d_.raw_codeword[0][0])==sram_code(data_a),
             "old independent physical data, directory, retire/eject or held response was changed by ingress staging");
        take(b);
        need(b.seen(BufferPromote)&&b.seen(GuardOffer)&&b.seen(Cas)&&b.seen(PhyPay)&&b.seen(BankAck)&&b.seen(VerifyResult)&&
             b.time[BufferCapture]<a.time[PhyPay]&&a.time[PhyPay]<a.time[OrderRetire]&&
             a.time[OrderRetire]<a.time[Eject]&&a.time[Eject]<b.time[BufferPromote]&&
             b.time[BufferPromote]<b.time[GuardOffer]&&b.time[GuardOffer]<=b.time[Guard]&&
             b.time[Guard]<b.time[SliceIn]&&b.time[SliceIn]<b.time[Cas]&&b.time[PhyPay]<b.time[VerifyResult]&&
             b.time[VerifyResult]<b.time[PublicPay]&&a.held&&*a.held==old_public&&!a.seen(PublicPay)&&
             captured_row(b,Different)&&actual_other_meta()==expected_meta(B,1,1)&&
             unpack<72>(d_.h0_other_line_codeword)==sram_code(data_b),
             "queued owner used an early handoff, altered original packet, or did not genuinely finish under old public hold");
        take(a,false);
        need(b.time[PublicPay]<a.time[PublicPay]&&captured_row(a,Low),
             "first actual public payment did not retain independently paid newer distinct-line result and authority");
    } else {
        phase_="idle other core's exact sibling offer remains blocked through live older physical transport";
        auto& u=offer(0,U,CrossId,Kind::Fill,data_u,Low,SharedLine);
        other=&u;
        const auto sibling_waits=[&] {
            return offers_[0]==&u&&!u.seen(Intake)&&!bit(d_.req_ready|d_.core_busy,0)&&
                   words<21>(d_.req_in[0])==u.offer&&!d_.buffer_capture&&!d_.buffer_pending&&!d_.buffer_promote&&
                   !field<21>(d_.observed_guarded_request[0],658,1)&&core_owned_[1]==&a&&!a.seen(PublicPay);
        };
        for(unsigned i=0;i<Hold;++i) {
            need(a_unpaid()&&sibling_waits(),"true same-line offer was captured while the older physical token was owed");
            ++n_.old_phy_held;tick();
        }
        a.release=true;
        until([&]{return a.held.has_value();},"genuine older read did not retire, eject, and hold original public result");
        need(sibling_waits()&&prior(a,PhyPay)&&prior(a,OrderRetire)&&prior(a,Eject)&&!slice_owned_[0]&&
             a.ord_slot<2&&!order_slot(d_.ord_active[0][a.ord_slot]).valid&&captured_row(a,Low),
             "same-line guard stopped at transport retirement/ejection instead of true original public payment");
        phase_="exact same-line offer waits through younger denied samples and real older public pay edge";
        for(unsigned i=0;i<Hold;++i) {
            need(sibling_waits()&&a.held&&!slice_owned_[0],"same-line offer escaped while other core was truly idle and old response held");
            ++n_.after_old_eject_block;tick();
        }
        take(a,false);
        need(!u.seen(Intake)&&offers_[0]==&u&&u.refused_hold>2*Hold&&!d_.buffer_pending,
             "true same-line contender accepted at old public pay edge");
        until([&]{return u.seen(Intake);},"original sibling request did not accept on a later legal edge");
        take(u);
        need(a.time[PublicPay]<u.time[Intake]&&!u.seen(BufferCapture)&&!u.seen(BufferPromote)&&
             u.h==a.h&&u.core!=a.core&&u.packet_id==a.packet_id&&(u.addr>>7)==(a.addr>>7)&&u.dir_way==a.dir_way&&
             u.seen(PhyPay)&&u.seen(BankAck)&&u.seen(VerifyResult)&&captured_row(u,SharedLine)&&
             actual_other_meta()==reset_b_meta&&unpack<72>(d_.h0_other_line_codeword)==reset_b_row&&
             unpack<72>(d_.raw_codeword[0][1])==sram_code(data_u),
             "ordinary later sibling acceptance did not keep real same-line/same-way data and permission evidence");
    }
    step(Hold);
    need(other&&other->seen(PublicPay)&&captured_row(*other,distinct?Different:SharedLine)&&
         actual_meta(0)==expected_meta(A,1,distinct?1u:3u)&&unpack<72>(d_.raw_codeword[0][0])==sram_code(data_a)&&
         !offers_[0]&&!offers_[1]&&!core_owned_[0]&&!core_owned_[1]&&!slice_owned_[0]&&!slice_owned_[1]&&
         !awaiting_bank_[0]&&!awaiting_bank_[1]&&!d_.buffer_pending&&!d_.buffer_capture&&!d_.buffer_promote&&
         !d_.buffer_transport_owned&&
         std::none_of(flights_.begin(),flights_.end(),[](const auto& f){return f.has_value();}),
         "real public owners, original data and authority, or modeled PHY ceased to reconcile after payment");
    need(init_rows_==std::array<unsigned,2>{8,8}&&order_retired_==std::array<unsigned,2>{2,0}&&
         n_.declarations==1&&n_.legal==2&&!n_.rejected&&n_.core_in==2&&n_.core_out==2&&
         n_.guarded_offers==2&&n_.guard==2&&n_.mesh_in==2&&n_.mesh_out==2&&n_.slice_in==2&&n_.slice_out==2&&n_.eject==2&&
         n_.order_issue==2&&n_.order_alloc==2&&n_.order_retire==2&&n_.mesh_same_node==1&&
         n_.storage==2&&n_.storage_results==2&&n_.p2==2&&n_.backing==2&&n_.foreground==2&&n_.typed_read==2&&
         n_.phy_reads==2&&n_.phy_pay==2&&!n_.phy_errors&&n_.read_lane_mask==(distinct?5u:3u)&&
         n_.bank_write==2&&!n_.bank_read&&n_.bank_ack==2&&n_.shared==2&&
         !n_.release_ack&&!n_.release_nack&&!n_.local_errors&&!n_.paired_dir_writes&&!n_.paired_dir_verified&&
         n_.dir_issue==2&&n_.dir_pay==2&&n_.lookup==2&&n_.lookup_words==8&&n_.verify_reads==2&&
         n_.verify_ok==2&&n_.dir_enc==2&&n_.dir_writes==2&&!n_.dir_already&&!n_.dir_denied&&
         n_.closed_hold>=Hold&&n_.old_phy_held==Hold&&n_.after_old_eject_block==(distinct?0u:Hold)&&
         n_.buffer_captures==unsigned(distinct)&&n_.buffer_promotions==unsigned(distinct)&&
         (distinct?n_.pending_samples>=Hold:n_.pending_samples==0),
         "actual single-home transport, paired data, and buffered versus same-line case counts did not reconcile");
    const auto other_dir=actual_dir_code(d_.dir_ram_rows[0][other->dir_way][dir_set(other->addr)]);
    std::cout<<"PASS p2_clean_paired_buffer_guarded_rs_soc_"<<(distinct?"distinct_line":"same_line")
             <<" checks="<<n_.checks<<" cycles="<<n_.cycles<<" declarations="<<n_.declarations
             <<" core_take="<<n_.core_in<<" core_pay="<<n_.core_out<<" guarded_offer="<<n_.guarded_offers
             <<" guarded_issue="<<n_.guard<<" order_alloc="<<n_.order_alloc<<" order_retire="<<n_.order_retire
             <<" ejection="<<n_.eject<<" buffer_take="<<n_.buffer_captures<<" buffer_promote="<<n_.buffer_promotions
             <<" pending_samples="<<n_.pending_samples<<" old_phy_held="<<n_.old_phy_held
             <<" after_old_eject_block="<<n_.after_old_eject_block<<" phy_read="<<n_.phy_reads
             <<" phy_pay="<<n_.phy_pay<<" read_lane_mask="<<n_.read_lane_mask<<" refresh_mask="<<n_.refresh_mask
             <<" bank_installs="<<n_.bank_write<<" dir_write="<<n_.dir_writes<<" dir_verified="<<n_.verify_ok
             <<" older_addr="<<a.addr<<" other_addr="<<other->addr<<" common_id="<<a.packet_id
             <<" other_bank="<<bank(other->addr)<<" other_bank_row="<<bank_row(other->addr)
             <<" other_dir_set="<<dir_set(other->addr)<<" other_dir_way="<<other->dir_way
             <<" other_dir_word="<<other_dir.word<<" other_dir_parity="<<unsigned(other_dir.parity)
             <<" old_phy_pay_at="<<a.time[PhyPay]<<" old_order_retire_at="<<a.time[OrderRetire]
             <<" old_eject_at="<<a.time[Eject]<<" old_public_pay_at="<<a.time[PublicPay]
             <<" old_public_held="<<a.public_hold<<" other_intake_at="<<other->time[Intake]
             <<" other_guard_offer_at="<<other->time[GuardOffer]<<" other_guard_issue_at="<<other->time[Guard]
             <<" other_phy_pay_at="<<other->time[PhyPay]<<" other_public_pay_at="<<other->time[PublicPay];
    if(distinct)std::cout<<" buffered_at="<<other->time[BufferCapture]<<" promoted_at="<<other->time[BufferPromote];
    else std::cout<<" sibling_refused_samples="<<other->refused_hold;
    std::cout<<'\\n';
    d_.final();
}
""")
    swap("""    if(argc!=1)return 2;
    try {
        VerilatedContext ctx;ctx.commandArgs(argc,argv);
        Bench b(ctx);b.run();return 0;
""","""    if(argc!=1&&(argc!=2||std::string(argv[1])!="--same-line"))return 2;
    try {
        VerilatedContext ctx;ctx.commandArgs(argc,argv);
        Bench b(ctx);b.run(argc==1?Mode::DistinctLine:Mode::SameLine);return 0;
""")
    swap('        std::cerr<<"FAIL p2_clean_paired_release_guarded_rs_soc "',
         '        std::cerr<<"FAIL p2_clean_paired_buffer_guarded_rs_soc "')
    output = src.encode("utf-8")
    inverse = src
    for before, after in reversed(edits):
        if inverse.count(after) != 1:
            raise ValueError(f"nonunique P137 inverse anchor: {after[:120]!r}")
        inverse = inverse.replace(after, before, 1)
    if inverse.encode("utf-8") != raw:
        raise ValueError("P137 inverse did not return the exact measured P135 input")
    sha, git = digests(output)
    return output, {
        "bytes": len(output), "edits": len(edits), "filename": FILENAME, "git_blob": git,
        "input_git_blob": SOURCE_GIT, "input_sha256": SOURCE_SHA, "inverse_verified": True, "sha256": sha,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output_dir", nargs="?", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check == (args.output_dir is not None):
        parser.error("provide either --check or a fresh output directory")
    try:
        result, receipt = project(args.source.read_bytes())
        if args.output_dir is not None:
            args.output_dir.mkdir()
            target = args.output_dir / FILENAME
            with target.open("xb") as stream:
                stream.write(result)
            if target.read_bytes() != result:
                raise ValueError("written P137 source differs from checked bytes")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")
    print(json.dumps(receipt, sort_keys=True))


if __name__ == "__main__":
    main()

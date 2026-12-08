#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the exact P130 mounted oracle into the optional disjoint-home DV."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

SOURCE = "tb_p2_upper_clean_release_guarded_rs_soc_top.cpp"
SOURCE_SHA256 = "d47668148d2388e28792e2e336a58c9f0560ab2829bb4b7bbf8789d03cdf9cce"
TARGET = "tb_p2_disjoint_clean_guarded_rs_soc_top.cpp"

CASES = r'''void Bench::mounted() {
    phase_="closed legal crossed lower A waits for the actual RS declaration";
    auto& a=offer(1,A,CrossId,Kind::Fill,data_a,true);
    for(unsigned i=0;i<Hold;++i){check_closed_offer(a);tick();}
    choose_format(Rs);
    phase_="independent crossed same-ID upper B pays while older lower A PHY debt remains";
    until([&]{return owed(a);},"older lower A never incurred its true stripe0 READ");
    const unsigned a_token=flights_[stripe(A)]->token;
    const auto still_owed=[&] {
        return owed(a)&&flights_[stripe(A)]->token==a_token&&!a.release&&!bit(d_.phy_cpl_valid,stripe(A))&&
               a.ord_slot<2&&!a.seen(StorageRsp)&&!a.seen(BankReq)&&!a.seen(PublicPay)&&
               bit(d_.owner_busy&d_.owner_backing_owed,home(A))&&core_owned_[1]==&a;
    };
    for(unsigned i=0;i<Hold;++i) {
        need(still_owed(),"older lower physical token or its original directory/storage owner changed");
        ++n_.held_a_phy;tick();
    }
    auto& h=offer(0,H,CrossId,Kind::Fill,data_h);
    until([&]{return h.held.has_value();},"younger crossed upper B did not return while lower A was owed");
    need(H+64==FourGiB&&prior(h,PhyPay)&&still_owed()&&h.packet_id==a.packet_id&&h.h!=a.h&&h.core!=a.core&&
         d_.core_busy==3&&actual_meta(1)==selected_meta(H,6)&&unpack<72>(d_.raw_codeword[1][1])==sram_code(data_h),
         "younger equal-ID peer missed its own high upper row/real completion or spent the older credit");
    for(unsigned i=0;i<Hold;++i) {
        need(still_owed()&&h.held&&core_owned_[0]==&h&&!h.seen(PublicPay),
             "upper public result hold disturbed earlier real lower physical debt");
        ++n_.held_a_phy;tick();
    }
    take(h,false);
    need(still_owed()&&prior(h,PublicPay),"upper peer payment failed to precede the actual older lower PHY pay");
    ++peer_paid_a_owed_;
    lower_cas_at_=a.time[Cas]; upper_public_at_=h.time[PublicPay];

    phase_="otherwise valid home0 upper sibling must pay locally while its lower peer is physically owed";
    auto& a_wrong=offer(0,A+64,0x80,Kind::Reject,{},false,2);
    need(bit(d_.req_ready,0)&&still_owed(),
         "wrong-home0 half was not a local candidate with genuine same-line lower debt");
    take(a_wrong);
    need(still_owed()&&a_wrong.seen(PublicPay)&&!a_wrong.seen(Guard)&&!a_wrong.seen(Eject),
         "locally rejected home0 upper sibling touched old lower debt or entered the real mesh");
    wrong_half_under_owner_|=1;

    a.release=true;
    phase_="same-line other-core lower GETS remains blocked through real older public payment";
    until([&]{return a.held.has_value();},"older lower A did not settle to its exact held DATA_S");
    need(prior(a,OrderRetire)&&prior(a,Eject)&&a.ord_slot<2&&!order_slot(d_.ord_active[0][a.ord_slot]).valid&&
         !a.seen(PublicPay)&&core_owned_[1]==&a&&bit(d_.core_busy,1)&&!bit(d_.core_busy,0),
         "same-line test lacked a free other core and an original result after genuine local retire/eject");
    auto& near=offer(0,A,0x71,Kind::Hit,data_a,false,1,GetS,1,{},2);
    for(unsigned i=0;i<Hold;++i) {
        need(offers_[0]==&near&&words<21>(d_.req_in[0])==near.offer&&!bit(d_.req_ready,0)&&!near.seen(Intake)&&
             a.held&&!a.seen(PublicPay)&&bit(d_.core_busy,1)&&!bit(d_.core_busy,0)&&
             !order_slot(d_.ord_active[0][a.ord_slot]).valid,
             "same-line other-core offer escaped the paid-core fence after genuine home return");
        ++n_.hold_a_after_retire;tick();
    }
    take(a,false);
    n_.warm_owner_denied=near.refused_hold;
    need(!near.seen(Intake)&&offers_[0]==&near&&!order_slot(d_.ord_active[0][a.ord_slot]).valid,
         "other-core same-line request accepted on the old public pay edge");
    until([&]{return near.seen(Intake);},"other-core lower warm offer never accepted on a later edge");
    first_lower_public_at_=a.time[PublicPay]; same_line_next_at_=near.time[Intake];
    need(first_lower_public_at_<same_line_next_at_&&n_.phy_reads==2&&n_.typed_read==2,
         "lower warm acceptance did not follow old public payment and exactly two settled fills");
    take(near);
    const auto low=find_site(A,near.dir_way);
    need(near.dir_way==a.dir_way&&near.seen(BankAck)&&!near.seen(Cas)&&low&&low->valid&&low->sharers==3,
         "genuine lower warm read did not add the other core to the original SF way");
    double_shared_at_=near.time[FinalDir];

    phase_="hold actual high upper warm result and independently reject its otherwise valid lower sibling";
    auto& h_warm=offer(0,H,0x72,Kind::Hit,data_h);
    until([&]{return h_warm.held.has_value();},"real same-upper high warm SRAM result missing");
    need(prior(h_warm,OrderRetire)&&prior(h_warm,Eject)&&h_warm.dir_way==h.dir_way&&!h_warm.seen(Cas),
         "high upper warm result lacked actual prior ejection, retirement or original directory way");
    auto& h_wrong=offer(1,H-64,0x81,Kind::Reject,{},false,1);
    need(bit(d_.req_ready,1)&&h_warm.held&&!h_warm.seen(PublicPay),
         "wrong-home1 half did not remain local during genuine older upper public ownership");
    take(h_wrong);
    need(h_warm.held&&!h_warm.seen(PublicPay)&&!h_wrong.seen(Guard)&&!h_wrong.seen(Eject),
         "locally rejected home1 lower sibling touched held upper ownership or the real mesh");
    wrong_half_under_owner_|=2;
    take(h_warm,false);
    need(!near.seen(Cas)&&!h_warm.seen(Cas)&&near.seen(BankAck)&&h_warm.seen(BankAck)&&
         n_.phy_reads==2&&n_.phy_pay==2&&n_.typed_read==2&&
         actual_meta(0)==selected_meta(A,1)&&actual_meta(1)==selected_meta(H,6),
         "authentic lower and upper warm accesses did not preserve both exact resident bit6 rows");

    phase_="local-only clean profile rejects exact illegal shapes and full-width boundaries";
    take(offer(1,A,0x82,Kind::Reject,{},false,3),false);
    take(offer(1,A,0x83,Kind::Reject,{},false,1,Op::COH_REQ_PUTS,1,pattern(0x39)),false);
    take(offer(1,A,0x84,Kind::Reject,{},false,1,Op::COH_REQ_PUTM),false);
    take(offer(0,H,0x85,Kind::Reject,{},false,2,Op::COH_REQ_GETM),false);
    take(offer(0,H,0x86,Kind::Reject,{},false,2,GetS,1),false);
    take(offer(1,A,0x87,Kind::Reject,{},false,1,GetS,1,pattern(0x96)),false);
    take(offer(1,OutsideLow,0x88,Kind::Reject,{},false,1),false); ++boundary_checks_;
    take(offer(1,FourGiB+A,0x89,Kind::Reject,{},false,1),false); ++boundary_checks_;
    take(offer(0,FourGiB+H,0x8a,Kind::Reject,{},false,2),false); ++boundary_checks_;
    release_round(a.dir_way,h.dir_way);
}

void Bench::release_round(unsigned low_sf_way,unsigned high_sf_way) {
    const auto low=find_site(A,low_sf_way), high=find_site(H,high_sf_way);
    need(low&&low->valid&&low->state==DirS&&low->sharers==3&&high&&high->valid&&high->state==DirS&&high->sharers==1,
         "release test lacked genuine independent two-reader low and sole-reader upper directory authorities");
    release_ways_={low_sf_way,high_sf_way};
    const auto saved_rows=rows_;
    const auto reads=n_.phy_reads, typed=n_.typed_read, writes=n_.bank_write, warm=n_.bank_read;
    const auto media_and_rows_unchanged=[&] {
        return n_.phy_reads==reads&&n_.typed_read==typed&&n_.bank_write==writes&&rows_==saved_rows&&
               actual_meta(0)==selected_meta(A,1)&&actual_meta(1)==selected_meta(H,6);
    };
    phase_="crossed low PUTS removes only its own bit, holds real WB_ACK independently";
    auto& first=offer(1,A,0x91,Kind::Release,{},false,1,Op::COH_REQ_PUTS,1,{},3);
    until([&]{return first.held.has_value();},"actual lower directory-only WB_ACK missing");
    const auto only_core0=find_site(A,low_sf_way);
    need(first.dir_way==low_sf_way&&prior(first,OrderRetire)&&prior(first,Eject)&&!first.seen(PublicPay)&&
         only_core0&&only_core0->valid&&only_core0->state==DirS&&only_core0->sharers==1&&
         n_.bank_read==warm&&media_and_rows_unchanged(),
         "real lower release altered unrelated readers, data, or physical state before held ACK");
    release_commit_[0]=first.time[FinalDir];

    phase_="independent upper last-reader PUTS pays while original lower WB_ACK remains held";
    auto& last=offer(0,H,0x92,Kind::Release,{},false,2,Op::COH_REQ_PUTS,6,{},1);
    take(last);
    const auto removed=find_site(H,high_sf_way);
    need(last.dir_way==high_sf_way&&removed&&!removed->valid&&removed->state==DirI&&!removed->sharers&&
         !removed->tracked&&removed->tag==(H>>7)&&first.held&&core_owned_[1]==&first&&!first.seen(PublicPay)&&
         release_commit_[0]<last.time[Intake]&&n_.bank_read==warm&&media_and_rows_unchanged(),
         "real upper last release reused/spent lower ACK or failed to invalidate the exact old high SF way only");
    release_commit_[1]=last.time[FinalDir]; release_public_[1]=last.time[PublicPay];
    ++peer_release_paid_held_;
    for(unsigned i=0;i<Hold;++i) {
        need(first.held&&!first.seen(PublicPay)&&core_owned_[1]==&first&&n_.bank_read==warm&&
             media_and_rows_unchanged(),"held lower WB_ACK or either selected data row was lost after upper release");
        ++n_.release_hold_after_retire;tick();
    }
    take(first,false);
    release_public_[0]=first.time[PublicPay];

    phase_="vacant duplicate upper PUTS reaches genuine lookup and order retirement but not data/dir commit";
    auto& vacant=offer(0,H,0x93,Kind::ReleaseDenied,{},false,2,Op::COH_REQ_PUTS,6,{},0);
    take(vacant);
    const auto still_removed=find_site(H,high_sf_way);
    need(vacant.seen(Lookup)&&vacant.seen(OrderRetire)&&!vacant.seen(FinalDir)&&!vacant.seen(StorageCmd)&&
         still_removed&&!still_removed->valid&&n_.bank_read==warm&&media_and_rows_unchanged(),
         "vacant exact upper duplicate minted authority, a data operation or a successful WB_ACK");

    phase_="reacquire vacant upper directory slot from still-resident true SRAM, no extra media";
    auto& reacq=offer(0,H,0x94,Kind::Hit,data_h,false,2,GetS,6,{},0);
    take(reacq);
    const auto re_shared=find_site(H,reacq.dir_way);
    need(reacq.seen(Transient)&&reacq.seen(BankAck)&&!reacq.seen(P2Req)&&!reacq.seen(Cas)&&
         n_.bank_read==warm+1&&media_and_rows_unchanged()&&re_shared&&re_shared->valid&&
         re_shared->state==DirS&&re_shared->sharers==1,
         "upper directory reacquisition did not owe the still-resident authentic upper SRAM row");
    reacquire_commit_at_=reacq.time[FinalDir];
}

void Bench::media_error() {
    phase_="genuine lower stripe0 READ waits, independently fill high peer before matched lower media error";
    choose_format(Rs);
    auto& a=offer(1,A,CrossId,Kind::MediaError,data_a,true);
    until([&]{return owed(a);},"actual lower failing READ never incurred a real PHY token");
    const unsigned token=flights_[stripe(A)]->token;
    const auto unpaid=[&] {
        return owed(a)&&flights_[stripe(A)]->token==token&&!a.release&&!bit(d_.phy_cpl_valid,stripe(A))&&
               a.seen(Transient)&&a.ord_slot<2&&!a.seen(StorageRsp)&&!a.seen(BankReq)&&!a.held;
    };
    for(unsigned i=0;i<Hold;++i) {
        need(unpaid(),"modeled unpaid lower media return mutated SRAM or sent an early terminal");
        ++n_.held_a_phy;tick();
    }
    auto& high=offer(0,H,CrossId,Kind::Fill,data_h);
    take(high);
    need(unpaid()&&prior(high,PublicPay)&&prior(high,PhyPay)&&high.seen(BankAck)&&
         n_.bank_write==1&&actual_meta(1)==selected_meta(H,6),
         "genuine high peer did not settle independently while exact lower physical error was withheld");
    ++peer_paid_a_owed_;
    lower_cas_at_=a.time[Cas]; upper_public_at_=high.time[PublicPay];
    phase_="pay exact owned lower READ error, invalidate only actual failed directory allocation, no low bank install";
    a.release=true;
    take(a);
    const auto failed=find_site(A,a.dir_way);
    need(a.seen(PhyPay)&&a.seen(TypedPay)&&a.seen(FinalDir)&&a.seen(OrderRetire)&&failed&&failed->canonical_invalid()&&
         !a.seen(BankReq)&&!a.seen(BankAck)&&n_.bank_write==1&&n_.bank_read==0&&n_.invalidate==1&&
         !d_.meta_valid[0]&&actual_meta(1)==selected_meta(H,6)&&!d_.slice_parked,
         "matched lower media failure corrupted peer, installed low SRAM or fabricated a SRAM ECC/coherent error");
    first_lower_public_at_=a.time[PublicPay];
    auto& warm=offer(0,H,0x63,Kind::Hit,data_h);
    take(warm);
    need(warm.dir_way==high.dir_way&&warm.seen(BankAck)&&!warm.seen(Cas)&&!warm.seen(P2Req)&&
         unpack<72>(d_.raw_codeword[1][1])==sram_code(data_h)&&n_.phy_reads==2,
         "independent high peer did not retain a real warm hit after lower typed failure");
}

void Bench::wrong_first() {
    phase_="closed valid lower stays offered while malformed high lower sibling produces a real local ERR";
    auto& a=offer(1,A,CrossId,Kind::Fill,data_a,true);
    for(unsigned i=0;i<Hold;++i){check_closed_offer(a);tick();}
    auto& rejected=offer(0,H-64,0x69,Kind::Reject,{},false,1);
    until([&]{return rejected.held.has_value();},"closed malformed high sibling never returned its local ERR");
    for(unsigned i=0;i<Hold;++i){check_closed_offer(a);tick();}
    take(rejected,false);
    auto& h=offer(0,H,CrossId,Kind::Fill,data_h,true);
    check_closed_offer(a);check_closed_offer(h);
    choose_format(0);
    n_.refresh_mask=0;
    d_.media_format=Rs;d_.media_format_valid=1;d_.eval();
    phase_="actual accepted wrong RS declaration locks both lawful core offers while each lane still refreshes";
    for(unsigned i=0;i<Hold||n_.refresh_mask!=15;++i) {
        need(i<1200&&!d_.media_format_ready&&!d_.mounted_media_format_ready&&d_.mounted_media_format_valid&&
             d_.media_format_fault&&n_.declarations==1,"valid-profile wrong first was retried or lacked real REF on all lanes");
        check_closed_offer(a);check_closed_offer(h);tick();
    }
    need(!a.seen(Intake)&&!h.seen(Intake)&&!a.seen(Guard)&&!h.seen(Guard)&&
         n_.rejected==1&&n_.core_out==1&&n_.core_in==1&&n_.refresh_mask==15&&
         offers_[1]==&a&&offers_[0]==&h,"cold immutable lawful packets escaped or malformed local result failed to pay");
}

void Bench::overlap() {
    phase_="separate overlap elaboration blocks both public format pay and actual delegated format VALID";
    auto& a=offer(1,A,CrossId,Kind::Fill,data_a,true);
    // This request would fit the alternate high grant by itself, including
    // its stock home; the two whole-line grants together are incompatible.
    auto& h=offer(0,OverlapHigh,CrossId,Kind::Fill,data_h,true);
    n_.refresh_mask=0;
    d_.media_format=Rs;d_.media_format_valid=1;d_.eval();
    for(unsigned i=0;i<Hold||n_.refresh_mask!=15;++i) {
        need(i<1200&&!d_.configuration_ok&&!d_.backing_windows_ok&&d_.media_format_valid&&
             !d_.media_format_ready&&!d_.mounted_media_format_valid&&!d_.media_format_fault&&
             !n_.declarations&&!d_.core_busy&&!d_.slice_busy,
             "invalid overlap allowed a real downstream descriptor, outer format pay or demand");
        check_closed_offer(a);check_closed_offer(h);tick();
    }
    need(offers_[1]==&a&&offers_[0]==&h&&n_.refresh_mask==15&&!n_.core_in&&!n_.core_out,
         "invalid overlap did not retain both denominator requests or autonomous refresh");
}

void Bench::finish() {
    step(Hold);
    const bool good=scenario_==Scenario::Mounted, wrong=scenario_==Scenario::WrongFirst;
    const bool invalid=scenario_==Scenario::Overlap, err=scenario_==Scenario::MediaError;
    const bool cold=wrong||invalid;
    const unsigned expected_legal=good?8u:err?3u:0u, expected_local=good?11u:wrong?1u:0u;
    const unsigned expected_rd=cold?0u:2u, expected_storage=good?5u:err?3u:0u;
    need(!core_owned_[0]&&!core_owned_[1]&&bool(offers_[0])==cold&&bool(offers_[1])==cold&&
         !slice_owned_[0]&&!slice_owned_[1]&&!awaiting_bank_[0]&&!awaiting_bank_[1]&&
         std::none_of(flights_.begin(),flights_.end(),[](const auto& f){return f.has_value();})&&
         n_.declarations==unsigned(!invalid)&&n_.core_in==n_.core_out&&n_.core_in==expected_legal+expected_local&&
         n_.legal==expected_legal&&n_.rejected==expected_local&&n_.guard==expected_legal&&
         n_.guard==n_.mesh_in&&n_.mesh_in==n_.mesh_out&&n_.mesh_out==n_.slice_in&&n_.slice_in==n_.slice_out&&
         n_.slice_out==n_.eject&&n_.order_issue==expected_legal&&n_.order_alloc==n_.order_issue&&
         n_.order_retire==n_.order_issue&&n_.sf_eval==n_.order_issue&&n_.storage==n_.storage_results&&
         n_.storage==expected_storage&&n_.phy_reads==expected_rd&&n_.phy_pay==expected_rd&&
         n_.p2==expected_rd&&n_.backing==expected_rd&&n_.foreground==expected_rd&&n_.typed_read==expected_rd&&
         n_.bank_ack==n_.bank_read+n_.bank_write&&n_.bank_write==(good?2u:unsigned(err))&&
         n_.bank_read==(good?3u:unsigned(err))&&n_.sf_hit==(good?4u:unsigned(err))&&
         n_.transient==(good?3u:expected_rd)&&n_.publish==(good?5u:err?2u:0u)&&
         n_.release_drop==unsigned(good)&&n_.release_last==unsigned(good)&&n_.release_ack==(good?2u:0u)&&
         n_.release_nack==unsigned(good)&&n_.mesh_same_node==unsigned(good)&&
         n_.release_hold_after_retire==(good?Hold:0u)&&peer_release_paid_held_==unsigned(good)&&
         (!good||(release_ways_[0]<4&&release_ways_[1]<4&&same_line_next_at_<double_shared_at_&&
                  double_shared_at_<release_commit_[0]&&release_commit_[0]<release_commit_[1]&&
                  release_commit_[1]<release_public_[1]&&release_public_[1]<release_public_[0]&&
                  release_public_[0]<reacquire_commit_at_))&&
         n_.invalidate==unsigned(err)&&n_.phy_errors==unsigned(err)&&n_.read_lane_mask==(cold?0u:9u)&&
         peer_paid_a_owed_==unsigned(!cold)&&(!cold?lower_cas_at_<upper_public_at_&&upper_public_at_<first_lower_public_at_:true)&&
         n_.hold_a_after_retire==(good?Hold:0u)&&n_.held_a_phy==(good?2u*Hold:err?Hold:0u)&&
         n_.warm_owner_denied==(good?Hold+1:0u)&&boundary_checks_==(good?3u:0u)&&
         wrong_half_under_owner_==(good?3u:0u)&&n_.closed_hold>=(good||cold?Hold:0u)&&
         (!cold||n_.refresh_mask==15)&&(!invalid||(n_.format_outer_samples>=Hold&&!n_.format_inner_samples)),
         "actual paired lower/upper mesh, directory, bank, modeled PHY and format ledger did not reconcile");
    const char* mode=good?"mounted":wrong?"wrong_first":invalid?"overlap":"lower_media_error";
    std::cout<<"PASS p2_disjoint_clean_guarded_rs_soc_"<<mode
             <<" checks="<<n_.checks<<" cycles="<<n_.cycles<<" declarations="<<n_.declarations
             <<" core_accept="<<n_.core_in<<" core_pay="<<n_.core_out<<" legal="<<n_.legal
             <<" local_err="<<n_.rejected<<" public_hold="<<n_.public_hold<<" guard_issue="<<n_.guard
             <<" mesh_req_in="<<n_.mesh_in<<" mesh_req_out="<<n_.mesh_out<<" slice_accept="<<n_.slice_in
             <<" slice_response="<<n_.slice_out<<" core_eject="<<n_.eject
             <<" order_issue="<<n_.order_issue<<" order_alloc="<<n_.order_alloc<<" order_retire="<<n_.order_retire
             <<" sf_eval="<<n_.sf_eval<<" sf_hit="<<n_.sf_hit<<" transient="<<n_.transient
             <<" shared_commit="<<n_.publish<<" media_invalidate="<<n_.invalidate
             <<" storage_issue="<<n_.storage<<" storage_result="<<n_.storage_results
             <<" p2_read="<<n_.p2<<" backing_read="<<n_.backing<<" foreground_read="<<n_.foreground
             <<" typed_read="<<n_.typed_read<<" phy_read="<<n_.phy_reads<<" phy_pay="<<n_.phy_pay
             <<" phy_error="<<n_.phy_errors<<" phy_read_lanes="<<n_.read_lane_mask
             <<" bank_write="<<n_.bank_write<<" bank_read="<<n_.bank_read<<" bank_ack="<<n_.bank_ack
             <<" refresh_mask="<<n_.refresh_mask<<" closed_hold="<<n_.closed_hold
             <<" older_lower_phy_hold="<<n_.held_a_phy<<" upper_public_paid_lower_phy_owed="<<peer_paid_a_owed_
             <<" lower_phy_issue_at="<<lower_cas_at_<<" upper_public_pay_at="<<upper_public_at_
             <<" lower_public_pay_at="<<first_lower_public_at_
             <<" old_public_hold_after_order_retire="<<n_.hold_a_after_retire
             <<" same_line_other_core_denied="<<n_.warm_owner_denied<<" exact_window_denials="<<boundary_checks_
             <<" wrong_half_local_under_owner_mask="<<wrong_half_under_owner_
             <<" high_exclusive_end="<<(cold?Wide{0}:H+64)
             <<" format_outer_samples="<<n_.format_outer_samples<<" format_inner_samples="<<n_.format_inner_samples
             <<" format_inner_ready_offer_samples="<<n_.format_inner_ready_samples;
    if(good)
        std::cout<<" local_mesh="<<n_.mesh_same_node<<" release_drop="<<n_.release_drop
                 <<" release_last="<<n_.release_last<<" release_acks="<<n_.release_ack<<" semantic_nack="<<n_.release_nack
                 <<" release_hold_after_retire="<<n_.release_hold_after_retire
                 <<" upper_release_paid_lower_public_held="<<peer_release_paid_held_
                 <<" low_sf_way="<<release_ways_[0]<<" high_sf_way="<<release_ways_[1]
                 <<" same_line_next_accept_at="<<same_line_next_at_<<" double_shared_at="<<double_shared_at_
                 <<" low_release_commit_at="<<release_commit_[0]<<" high_release_commit_at="<<release_commit_[1]
                 <<" low_release_pay_at="<<release_public_[0]<<" high_release_pay_at="<<release_public_[1]
                 <<" high_reacquire_commit_at="<<reacquire_commit_at_;
    std::cout<<'\n';
    d_.final();
}

void Bench::run() {
    if(scenario_==Scenario::Mounted)mounted();
    else if(scenario_==Scenario::MediaError)media_error();
    else if(scenario_==Scenario::WrongFirst)wrong_first();
    else overlap();
    finish();
}
'''

EDITS = (
    ("different optional profile",
     r'''// Directed upper-only clean GETS through real NoC, directory, paired stock SRAM,
// registered P2 owner and guarded RS backing. Only the requesters/PHY are modeled.''',
     r'''// Disjoint lower/upper clean GETS and PUTS through real NoC and directory,
// paired stock SRAM, registered P2 owner and modeled guarded RS backing.'''),
    ("concrete passive generated header",
     r'''#include "Vtb_p2_upper_clean_release_guarded_rs_soc_top.h"''',
     r'''#include "Vtb_p2_disjoint_clean_guarded_rs_soc_top.h"'''),
    ("concrete passive generated model",
     r'''    Vtb_p2_upper_clean_release_guarded_rs_soc_top d_;''',
     r'''    Vtb_p2_disjoint_clean_guarded_rs_soc_top d_;'''),
    ("independent input vector identities",
     r'''constexpr unsigned Upper = 2, Rs = 1, None = std::numeric_limits<unsigned>::max();''',
     r'''constexpr unsigned Rs = 1, None = std::numeric_limits<unsigned>::max();'''),
    ("complete selected and rejected geometry",
     r'''constexpr Wide A = UINT64_C(0x2040), H = UINT64_C(0xffffffc0), Failed = UINT64_C(0xffffff40);
constexpr Wide FourGiB = UINT64_C(0x100000000);
constexpr unsigned CrossId = 0x52;''',
     r'''constexpr Wide A = UINT64_C(0x2000), H = UINT64_C(0xffffffc0), HighSiteF = UINT64_C(0xffffff40);
constexpr Wide FourGiB = UINT64_C(0x100000000), OutsideLow = UINT64_C(0x2200), OverlapHigh = UINT64_C(0x2140);
constexpr unsigned CrossId = 0xad;'''),
    ("encoded bank way and actual fixed observer rows",
     r'''constexpr unsigned upper_way = 2 * PrefWay + 1;
constexpr unsigned bank_row(Wide addr) { return (set(addr) / 2) * 8 + upper_way; }''',
     r'''constexpr unsigned sector_index(Wide addr) { return unsigned((addr >> 6) & 1u); }
constexpr unsigned clean_mask(unsigned h) { return 1u << h; }
constexpr unsigned encoded_way(Wide addr) { return 2 * PrefWay + sector_index(addr); }
constexpr unsigned bank_row(Wide addr) { return (set(addr) / 2) * 8 + encoded_way(addr); }
constexpr unsigned dir_site(Wide addr) {
    return (addr>>7)==(A>>7)?0u:(addr>>7)==(H>>7)?1u:(addr>>7)==(HighSiteF>>7)?2u:None;
}
constexpr unsigned sf_set(Wide addr) { return unsigned((addr >> 7) & 7u); }'''),
    ("static width/home/mask/row and passive directory geometry",
     r'''static_assert(home(A) == 0 && home(H) == 1 && home(Failed) == 1 && H + 64 == FourGiB);
static_assert(stripe(A) == 1 && stripe(H) == 3 && stripe(Failed) == 1);
static_assert(bank(A) == 0 && bank_row(A) == 5 && bank(H) == 1 && bank_row(H) == 13);
static_assert(home(FourGiB + A) == home(A));

const Beat data_a = pattern(0x29), data_h = pattern(0xc1), data_f = pattern(0x74);''',
     r'''static_assert(home(A)==0 && home(A+64)==0 && home(H)==1 && home(H-64)==1 && H+64==FourGiB);
static_assert(stripe(A)==0 && stripe(H)==3 && sector_index(A)==0 && sector_index(H)==1);
static_assert(bank(A)==0 && bank_row(A)==4 && bank(H)==1 && bank_row(H)==13);
static_assert(home(HighSiteF)==1 && sf_set(A)==0 && sf_set(H)==7 && sf_set(HighSiteF)==6);
static_assert(home(FourGiB+A)==0 && home(FourGiB+H)==1 && home(OutsideLow)==0 && sector_index(OutsideLow)==0);
static_assert(home(OverlapHigh)==1 && sector_index(OverlapHigh)==1 && OverlapHigh+64==UINT64_C(0x2180));

const Beat data_a = pattern(0x29), data_h = pattern(0xc1);'''),
    ("separate deliberately invalid elaboration",
     r'''enum class Scenario { Mounted, MediaError, WrongFirst };''',
     r'''enum class Scenario { Mounted, MediaError, WrongFirst, Overlap };'''),
    ("exact data bank metadata includes only selected half",
     r'''Meta upper_meta(Wide addr, unsigned partition) {
    const auto tag = addr >> 9;
    auto bits = (tag<<7) | (partition<<4) | (Upper<<2);
    unsigned parity = 0;
    for (unsigned b = 0; bits; ++b, bits >>= 1) parity ^= unsigned(bits&1) << (b&1);
    return {tag, partition, Upper, 0, parity};
}''',
     r'''Meta selected_meta(Wide addr, unsigned partition) {
    const auto tag = addr >> 9;
    const auto valid = 1u << sector_index(addr);
    auto bits = (tag<<7) | (partition<<4) | (valid<<2);
    unsigned parity = 0;
    for (unsigned b = 0; bits; ++b, bits >>= 1) parity ^= unsigned(bits&1) << (b&1);
    return {tag, partition, valid, 0, parity};
}'''),
    ("separate true format seam counters and remove stale same-profile count",
     r'''    unsigned release_hold_after_retire = 0, release_peer_denied = 0, mesh_same_node = 0;''',
     r'''    unsigned release_hold_after_retire = 0, mesh_same_node = 0;
    unsigned format_outer_samples = 0, format_inner_samples = 0, format_inner_ready_samples = 0;'''),
    ("only two known backing images",
     r'''        : d_(&ctx), scenario_(scenario), backing_code_{encode(data_a),encode(data_h),encode(data_f)} {''',
     r'''        : d_(&ctx), scenario_(scenario), backing_code_{encode(data_a),encode(data_h)} {'''),
    ("two independent exact physical model witnesses",
     r'''    const std::array<Code,3> backing_code_;''',
     r'''    const std::array<Code,2> backing_code_;'''),
    ("per-site physical directory data/parity oracle and actual edge lineage",
     r'''    std::array<std::optional<DirEntry>,4> low_way_{};
    unsigned mount_write_ = 0, peer_paid_a_owed_ = 0, boundary_checks_ = 0;
    unsigned release_shared_way_ = None, release_double_shared_at_ = 0;
    unsigned release_first_commit_at_ = 0, release_first_paid_at_ = 0;
    unsigned release_last_intake_at_ = 0, release_last_commit_at_ = 0, release_last_paid_at_ = 0;
    unsigned release_reacquire_at_ = 0;''',
     r'''    std::array<std::array<std::optional<DirEntry>,4>,3> directory_rows_{};
    unsigned mount_write_ = 0, peer_paid_a_owed_ = 0, boundary_checks_ = 0;
    unsigned wrong_half_under_owner_ = 0, peer_release_paid_held_ = 0;
    unsigned lower_cas_at_ = 0, upper_public_at_ = 0, first_lower_public_at_ = 0;
    unsigned same_line_next_at_ = 0, double_shared_at_ = 0, reacquire_commit_at_ = 0;
    std::array<unsigned,2> release_ways_{None,None}, release_commit_{}, release_public_{};

    const DirEntry* find_site(Wide addr,unsigned way) const {
        const auto site=dir_site(addr);
        if(site>=directory_rows_.size()||way>=directory_rows_[site].size())return nullptr;
        const auto& item=directory_rows_[site][way];
        return item?&*item:nullptr;
    }'''),
    ("exact physical selected address and no new backing images on invalid overlap",
     r'''        need(t.external_read() && (t.addr == A || t.addr == H || t.addr == Failed),
             "unexpected real media demand outside modeled backing fixture");
        return backing_code_[t.addr == A ? 0u : t.addr == H ? 1u : 2u];''',
     r'''        need(t.external_read() && (t.addr == A || t.addr == H),
             "unexpected real media demand outside modeled disjoint backing fixture");
        return backing_code_[t.addr == A ? 0u : 1u];'''),
    ("the default raw mask is requested from independent home geometry",
     r'''                 bool hold = false, unsigned mask = Upper, Op op = GetS,''',
     r'''                 bool hold = false, unsigned mask = None, Op op = GetS,'''),
    ("independent exact per-home release check",
     r'''    void release_round(unsigned actual_a_way);''',
     r'''    void release_round(unsigned low_sf_way,unsigned high_sf_way);'''),
    ("add distinct invalid model scenario",
     r'''    void wrong_first();
    void finish();''',
     r'''    void wrong_first();
    void overlap();
    void finish();'''),
    ("real board gates agree with actual expected build variant",
     r'''    need(n_.cycles<5000 && d_.configuration_ok && d_.backing_windows_ok && d_.storage_format==Rs &&''',
     r'''    const bool profile_ok=scenario_!=Scenario::Overlap;
    need(n_.cycles<5000 && bool(d_.configuration_ok)==profile_ok &&
         bool(d_.backing_windows_ok)==profile_ok && d_.storage_format==Rs &&'''),
    ("clean cohort wording",
     r'''         "clean upper GETS generated legacy fill, snoop, race or write transport");''',
     r'''         "clean disjoint profile generated legacy fill, snoop, race or write transport");'''),
    ("observe both sides of real format declaration (invalid raw READY is sampled, not forced)",
     r'''    if(d_.media_format_valid&&d_.media_format_ready) {
        need(!mount_write_&&d_.media_format==(scenario_==Scenario::WrongFirst?0u:Rs),''',
     r'''    need(bool(d_.mounted_media_format_valid)==(profile_ok&&bool(d_.media_format_valid))&&
         bool(d_.media_format_ready)==(profile_ok&&bool(d_.mounted_media_format_ready)),
         "public format gate lost actual inner VALID/READY separation at the attached backend");
    n_.format_outer_samples+=bool(d_.media_format_valid);
    n_.format_inner_samples+=bool(d_.mounted_media_format_valid);
    n_.format_inner_ready_samples+=bool(d_.media_format_valid&&d_.mounted_media_format_ready);
    if(d_.media_format_valid&&d_.media_format_ready) {
        need(d_.mounted_media_format_valid&&d_.mounted_media_format_ready&&
             !mount_write_&&d_.media_format==(scenario_==Scenario::WrongFirst?0u:Rs),'''),
    ("both immutable physical 576-bit rows have actual per-sector accounting",
     r'''                 "actual lower sibling or physical upper SRAM row changed outside expected write");''',
     r'''                 "actual selected or sibling physical SRAM row changed outside expected write");'''),
    ("all selected directory sites have true independent physical SRAM+parity checks",
     r'''    // The passive named directory RAM views are the original slice0 sites.
    // Slice1 is checked at real write-enable, exact readback hit and bank rows.
    for(unsigned way=0;way<4;++way)if(low_way_[way]) {
        const auto& expected=*low_way_[way];
        need(bool(d_.dir_site_valid[0][way])==expected.valid&&
             d_.dir_site_state[0][way]==expected.state&&bool(d_.dir_site_poison[0][way])==expected.poison&&
             field<3>(d_.dir_site_codeword[0][way],0,64)==expected.payload()&&
             field<3>(d_.dir_site_codeword[0][way],64,8)==p2_ref::hsiao_parity(expected.payload()),
             "actual low directory SRAM data/state/parity disagreed with the captured way's update");
    }''',
     r'''    // Observe physical SF RAM at home0/set0, home1/set7 and home1/set6;
    // no equality between these actual chosen ways and paired data way 2.
    for(unsigned site=0;site<directory_rows_.size();++site)for(unsigned way=0;way<4;++way)
        if(directory_rows_[site][way]) {
            const auto& expected=*directory_rows_[site][way];
            need(bool(d_.dir_site_valid[site][way])==expected.valid&&
                 d_.dir_site_state[site][way]==expected.state&&bool(d_.dir_site_poison[site][way])==expected.poison&&
                 field<3>(d_.dir_site_codeword[site][way],0,64)==expected.payload()&&
                 field<3>(d_.dir_site_codeword[site][way],64,8)==p2_ref::hsiao_parity(expected.payload()),
                 "actual directory SRAM data/state/parity disagreed with its original home/set/way update");
        }'''),
    ("true independent final directory shadow follows every genuine commit",
     r'''        if(s==0) {
            need((t.addr>>7)==(A>>7),"unexpected low directory site in bounded oracle");
            low_way_[t.dir_way]=ent;
        }''',
     r'''        const auto site=dir_site(t.addr);
        need(site<directory_rows_.size()&&s==(site==0?0u:1u),"unexpected true directory home/site in bounded oracle");
        directory_rows_[site][t.dir_way]=ent;'''),
    ("exact storage issue preserves request-selected half and independently trusted home mask",
     r'''                 d_.storage_cmd_sector_mask[s]==Upper&&d_.storage_cmd_repl_way[s]==PrefWay&&''',
     r'''                 d_.storage_cmd_sector_mask[s]==t.sector_mask&&t.sector_mask==clean_mask(s)&&
                 d_.storage_cmd_repl_way[s]==PrefWay&&'''),
    ("full result preserves typed sector identity",
     r'''                 d_.storage_rsp_partition[s]==t.partition&&d_.storage_rsp_sector_mask[s]==Upper&&''',
     r'''                 d_.storage_rsp_partition[s]==t.partition&&d_.storage_rsp_sector_mask[s]==t.sector_mask&&
                 t.sector_mask==clean_mask(s)&&'''),
    ("actual bank acknowledgement's independent widened way",
     r'''                 d_.bank_rsp_way[s][b]==upper_way&&''',
     r'''                 d_.bank_rsp_way[s][b]==encoded_way(t->addr)&&'''),
    ("actual request uses the expected encoded SRAM index",
     r'''             d_.bank_req_set[s][b]==set(current.addr)&&d_.bank_req_way[s][b]==upper_way&&''',
     r'''             d_.bank_req_set[s][b]==set(current.addr)&&d_.bank_req_way[s][b]==encoded_way(current.addr)&&
             sector_index(current.addr)==s&&current.sector_mask==clean_mask(s)&&'''),
    ("only the genuinely committed lower or upper SRAM row is written",
     r'''            rows_[s][1]=code;
            meta_shadow_[s]=upper_meta(current.addr,current.partition);''',
     r'''            rows_[s][sector_index(current.addr)]=code;
            meta_shadow_[s]=selected_meta(current.addr,current.partition);'''),
    ("exact warm selected metadata",
     r'''            need(!current.seen(P2Req)&&actual_meta(s)==upper_meta(current.addr,current.partition),
                 "warm accepted upper SRAM read was not on exact existing shared line");''',
     r'''            need(!current.seen(P2Req)&&actual_meta(s)==selected_meta(current.addr,current.partition),
                 "warm accepted SRAM read was not on the exact existing shared sector/partition");'''),
    ("full host packet immutable; independently checked shape for every positive",
     r'''    t.sector_mask=mask;t.addr=addr;t.op=op;t.kind=kind;t.input=operand;t.backing=backing_data;t.release=!hold;
    t.prior_sharers=prior_sharers==None?(kind==Kind::Hit?(1u<<c):0u):prior_sharers;''',
     r'''    t.sector_mask=mask==None?clean_mask(h):mask;
    t.addr=addr;t.op=op;t.kind=kind;t.input=operand;t.backing=backing_data;t.release=!hold;
    need(!t.legal()||(t.sector_mask==clean_mask(h)&&sector_index(addr)==h&&t.partition==part(h)),
         "positive fixture does not use the exact physical home's selected half/partition");
    t.prior_sharers=prior_sharers==None?(kind==Kind::Hit?(1u<<c):0u):prior_sharers;'''),
    ("explain format qualification rather than hardcode one half",
     r'''         "closed mount admitted exact clean upper input or generated downstream demand");''',
     r'''         "closed mount admitted an exact clean input or generated downstream demand");'''),
    ("CLI exact separate mounted/negative modes",
     r'''        if(flag=="--upper-media-error")mode=Scenario::MediaError;
        else if(flag=="--wrong-first")mode=Scenario::WrongFirst;
        else {std::cerr<<"unknown P129 fixture mode "<<flag<<'\n';return 2;}''',
     r'''        if(flag=="--lower-media-error")mode=Scenario::MediaError;
        else if(flag=="--wrong-first")mode=Scenario::WrongFirst;
        else if(flag=="--overlap")mode=Scenario::Overlap;
        else {std::cerr<<"unknown P131 fixture mode "<<flag<<'\n';return 2;}'''),
    ("distinct real failure provenance",
     r'''        std::cerr<<"FAIL p2_upper_clean_release_guarded_rs_soc "<<e.what()<<''',
     r'''        std::cerr<<"FAIL p2_disjoint_clean_guarded_rs_soc "<<e.what()<<'''),
    ("actual corner case wording 1",
     r'''actual cold upper miss did not reserve a clean empty transient directory authority''',
     r'''actual cold miss did not reserve a clean empty transient directory authority'''),
    ("actual corner case wording 2",
     r'''matched upper media failure left a valid/shared/poisoned directory authority''',
     r'''matched lower media failure left a valid/shared/poisoned directory authority'''),
    ("actual corner case wording 3",
     r'''clean upper grant did not commit true forced-shared requester authority''',
     r'''clean grant did not commit true forced-shared requester authority'''),
    ("actual corner case wording 4",
     r'''typed storage offer lost exact real read op, source, upper address/mask or trusted way''',
     r'''typed storage offer lost exact real read op, source, selected-half address/mask or trusted way'''),
    ("actual corner case wording 5",
     r'''actual widened bank response changed selected upper physical way/type or clean read codeword''',
     r'''actual widened bank response changed the selected way/type or clean read codeword'''),
    ("actual corner case wording 6",
     r'''cache accessed an unowned, duplicated, lower, or incorrect widened physical bank row''',
     r'''cache accessed an unowned, duplicated or incorrect half of the widened physical bank row'''),
    ("actual corner case wording 7",
     r'''upper SRAM install was before actual matched media result or used the wrong complete codeword''',
     r'''SRAM install was before actual matched media result or used the wrong complete codeword'''),
    ("actual corner case wording 8",
     r'''upper-only modeled PHY observed a WRITE or unknown/data opcode''',
     r'''clean-only modeled PHY observed a WRITE or unknown/data opcode'''),
    ("actual corner case wording 9",
     r'''actual P97 foreground request aliased upper beat, operation, tag or partition source''',
     r'''actual P97 foreground request aliased full selected beat, operation, tag or partition source'''),
)

def replace_unique(contents, before, after, label):
    if before == after or contents.count(before) != 1:
        raise ValueError(f"not exactly one effective P131 anchor: {label}")
    return contents.replace(before, after, 1)


def project(original):
    if sha256(original).hexdigest() != SOURCE_SHA256:
        raise ValueError("not the exact P130 mounted C++ driver")
    text = original.decode("utf-8")
    start, stop = "void Bench::mounted() {\n", "} // namespace\n"
    if text.count(start) != 1 or text.count(stop) != 1:
        raise ValueError("nonunique P130 scenario boundaries")
    prior_cases, after = text.split(start, 1)[1].split(stop, 1)
    if not prior_cases or not after:
        raise ValueError("missing P130 scenario or main")
    edits = EDITS + (("disjoint mounted/physical error/wrong-first/overlap cases", start + prior_cases, CASES),)
    derived = text
    for label, before, after in edits:
        derived = replace_unique(derived, before, after, label)
    inverse = derived
    for label, before, after in reversed(edits):
        inverse = replace_unique(inverse, after, before, label + " inverse")
    if inverse.encode("utf-8") != original:
        raise ValueError("P131 inverse did not restore exact P130 bytes")
    return derived.encode("utf-8"), len(edits)


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path, nargs="?")
    parser.add_argument("--check", action="store_true", help="check deterministic derivation without writing")
    args = parser.parse_args()
    if args.check == (args.out is not None):
        parser.error("provide a new output directory or --check")
    if args.source.name != SOURCE:
        raise ValueError("wrong P130 mounted-driver basename")
    result, sites = project(args.source.read_bytes())
    if args.out is not None:
        args.out.mkdir()
        with (args.out / TARGET).open("xb") as output:
            output.write(result)
    print(json.dumps({
        "bytes": len(result), "edits": sites, "filename": TARGET,
        "input_sha256": SOURCE_SHA256, "inverse_verified": True,
        "sha256": sha256(result).hexdigest(),
    }, sort_keys=True))


if __name__ == "__main__":
    main()

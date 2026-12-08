#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive opt-in P125 mounted lender custody DV from exact P124 C++.

The original stock, c8 physical, and typed P124 scoreboards remain in use.
Only explicit P125 modes continue after the original typed receipt pays.
"""
import argparse
import hashlib
import json
from pathlib import Path

SOURCE = "0147ef99dba6403fc87157b4e9cfc12485d65d34b094a3f121858b0205044799"
OUTPUT = "tb_stock_failed_source_lender_custody.cpp"

EDITS = (
    ("exact generated board header", r'''#include "Vtb_dxa_stock_failed_source_window_maintenance_top.h"''', r'''#include "Vtb_dxa_stock_failed_source_lender_custody_top.h"'''),
    ("separate new directed modes", r'''enum class MaintenanceMode { None, Verify, UpperWriteError };''', r'''enum class MaintenanceMode { None, Verify, UpperWriteError };
enum class CustodyMode { None, Apply, DenyWriteError };'''),
    ("model and new optional choice", r'''    Vtb_dxa_stock_failed_source_window_maintenance_top d;
    const Mode mode;
    const bool late_probe;
    const MaintenanceMode maintenance_mode;''', r'''    Vtb_dxa_stock_failed_source_lender_custody_top d;
    const Mode mode;
    const bool late_probe;
    const MaintenanceMode maintenance_mode;
    const CustodyMode custody_mode;'''),
    ("independent actual lender ledger", r'''    unsigned maintenance_results=0,maintenance_held=0,maintenance_retry_hold=0;
    unsigned pre_dcr_write''', r'''    unsigned maintenance_results=0,maintenance_held=0,maintenance_retry_hold=0;
    struct LenderImage {
        unsigned prepared,loaned,failed,live,write_paid,b_paid,prefix,status,quarantine;
        Quad epoch;
        bool operator==(const LenderImage& x) const {
            return prepared==x.prepared&&loaned==x.loaned&&failed==x.failed&&live==x.live&&write_paid==x.write_paid&&
                   b_paid==x.b_paid&&prefix==x.prefix&&status==x.status&&quarantine==x.quarantine&&epoch==x.epoch;
        }
    };
    struct CustodyHead {
        Word tag,maintenance_tag,slot,source_epoch,group_epoch,base,end;
        unsigned status,before,after,failed;
        bool operator==(const CustodyHead& x) const {
            return tag==x.tag&&maintenance_tag==x.maintenance_tag&&slot==x.slot&&source_epoch==x.source_epoch&&
                   group_epoch==x.group_epoch&&base==x.base&&end==x.end&&status==x.status&&before==x.before&&
                   after==x.after&&failed==x.failed;
        }
    };
    std::optional<LenderImage> custody_before;
    std::optional<CustodyHead> custody_held,custody_paid_result;
    unsigned custody_p124_payment=0,custody_proofs=0,custody_before_pay_hold=0,custody_cmd_at=0;
    unsigned custody_take_at=0,custody_transition_at=0,custody_ack_at=0,custody_result_at=0;
    unsigned custody_result_hold=0,custody_denied_safe=0,custody_rearm_hold=0,custody_retry_hold=0;
    unsigned custody_arm_cmd=0,custody_arm_take=0,custody_arm_transition=0,custody_arm_ack=0;
    unsigned pre_dcr_write'''),
    ("no custody application in the old stock phase", r'''            observe_maintenance_before_revoke_payment();
            abort_edges();''', r'''            observe_maintenance_before_revoke_payment();
            no_custody_apply_before_p124();
            abort_edges();'''),
    ("init new host bundle", r'''        d.p124_cmd_valid=d.p124_result_ready=d.p124_cmd_slot=0;''', r'''        d.p125_cmd_valid=d.p125_result_ready=d.p125_cmd_slot=0;
        d.p125_cmd_tag=d.p125_cmd_maintenance_tag=d.p125_cmd_source_epoch=d.p125_cmd_group_epoch=0;
        d.p125_cmd_source_base=d.p125_cmd_source_end=0;
        d.p124_cmd_valid=d.p124_result_ready=d.p124_cmd_slot=0;'''),
    ("old late DCR remains unauthorized", r'''                         &&!d.p124_cmd_ready&&!d.p124_result_valid&&!maintenance_path_visible()
                         &&!d.p123_revoke_taken&&!d.p123_ack_fire&&!d.p123_result_valid''', r'''                         &&!d.p124_cmd_ready&&!d.p124_result_valid&&!maintenance_path_visible()
                         &&!d.p125_cmd_ready&&!d.p125_actual_prior_book&&!premature_custody_activity()
                         &&!d.p123_revoke_taken&&!d.p123_ack_fire&&!d.p123_result_valid'''),
    ("only the new phase expects a new lender preparation mask", r'''    void retained_maintenance_fence() {
        const auto& j=jobs[0];''', r'''    void retained_maintenance_fence(unsigned expected_prepared=3) {
        const auto& j=jobs[0];'''),
    ("keep actual W/B and original quarantine constraints", r'''             d.fill_source_paid_prefix_bytes==0x8080&&d.fill_quarantined==2&&d.fill_source_prepared==3&&''', r'''             d.fill_source_paid_prefix_bytes==0x8080&&d.fill_quarantined==2&&
             d.fill_source_prepared==expected_prepared&&'''),
    ("observe real original held or paid P124 receipt", r'''        need(cycles<18000,"bounded true maintenance phase exceeded total stock checkpoint budget");
        settle();
        retained_maintenance_fence();''', r'''        need(cycles<18000,"bounded true maintenance phase exceeded total stock checkpoint budget");
        settle();
        observe_custody_predecessor();
        retained_maintenance_fence();'''),
    ("same P124 assertion after being paid, before custody", r'''        need(maintenance_held>=hold&&maintenance_results==1&&maintenance_writes==2&&
             maintenance_reads==(maintenance_write_error()?0u:2u)&&
             maintenance_errors==unsigned(maintenance_write_error())&&maintenance_native==maintenance_ops()&&
             maintenance_next==maintenance_ops()&&
             backing[BSrc0]==maintenance_zero_code()&&
             backing[BSrc1]==(maintenance_write_error()?maintenance_preimage[BSrc1]:maintenance_zero_code())&&
             !maintenance_hold&&maintenance_paid_result&&bool(d.p124_parked)==maintenance_write_error()&&
             phy_reads==8&&phy_writes==6&&phy_errors==1&&guard_admits==14&&native_retire==14,
             "maintenance wrote/verified the wrong prefix, duplicated obligations, or rewrote frozen original accounting");
        const auto& paid=*maintenance_paid_result;''', r'''        verify_paid_maintenance();
        const auto& paid=*maintenance_paid_result;'''),
    ("move unchanged P124 paid assertion to shared checkpoint", r'''    void run_maintenance() {
        auto& j=jobs[0];''', r'''    void verify_paid_maintenance() {
        need(maintenance_held>=hold&&maintenance_results==1&&maintenance_writes==2&&
             maintenance_reads==(maintenance_write_error()?0u:2u)&&
             maintenance_errors==unsigned(maintenance_write_error())&&maintenance_native==maintenance_ops()&&
             maintenance_next==maintenance_ops()&&
             backing[BSrc0]==maintenance_zero_code()&&
             backing[BSrc1]==(maintenance_write_error()?maintenance_preimage[BSrc1]:maintenance_zero_code())&&
             !maintenance_hold&&maintenance_paid_result&&bool(d.p124_parked)==maintenance_write_error()&&
             phy_reads==8&&phy_writes==6&&phy_errors==1&&guard_admits==14&&native_retire==14,
             "maintenance wrote/verified the wrong prefix, duplicated obligations, or rewrote frozen original accounting");
    }
    void run_maintenance() {
        auto& j=jobs[0];'''),
    ("retain immutable new command across earlier receipt hold", r'''        maintenance_until([&]{return bool(d.p124_result_valid);},"paid c8 operations did not make a result");
        for(unsigned n=0;n<hold;++n)maintenance_tick();''', r'''        maintenance_until([&]{return bool(d.p124_result_valid);},"paid c8 operations did not make a result");
        if(custody_mode!=CustodyMode::None)offer_custody();
        for(unsigned n=0;n<hold;++n)maintenance_tick();'''),
    ("new phase starts only after complete immutable P124 proof", r'''        d.p124_result_ready=0;
        phase="retain the same source lease and refuse a second maintenance command";''', r'''        d.p124_result_ready=0;
        if(custody_mode!=CustodyMode::None) {
            verify_paid_maintenance();
            run_custody(j);
            return;
        }
        phase="retain the same source lease and refuse a second maintenance command";'''),
    ("isolated post-pay acceptance ledger", r'''    void mounted() {
        fill_both();run_job(jobs[0]);''', r'''    static constexpr Word custody_tag=0x4c451125;
    bool custody_apply_case() const {return custody_mode==CustodyMode::Apply;}
    bool premature_custody_activity() const {
        return d.p125_lender_taken||d.p125_lower_ack_fire||d.p125_result_valid||d.p125_lender_failed_held;
    }
    LenderImage lender_image() const {
        return {d.fill_source_prepared,d.p125_lender_loaned,d.p125_lender_failed_held,d.fill_lease_active,
                d.fill_source_write_paid_mask,d.fill_source_b_paid,d.fill_source_paid_prefix_bytes,d.fill_status,
                d.fill_quarantined,d.fill_lease_epoch};
    }
    bool custody_offer_is(Word tag) const {
        return d.p125_cmd_valid&&d.p125_cmd_tag==tag&&d.p125_cmd_maintenance_tag==maintenance_tag&&
               d.p125_cmd_slot==1&&d.p125_cmd_source_epoch==source_epochs[1]&&d.p125_cmd_group_epoch==epochs[0]&&
               d.p125_cmd_source_base==source_bases[1]&&d.p125_cmd_source_end==source_bases[1]+128;
    }
    void offer_custody(Word tag=custody_tag) {
        d.p125_cmd_valid=1;d.p125_cmd_tag=tag;d.p125_cmd_maintenance_tag=maintenance_tag;
        d.p125_cmd_slot=1;d.p125_cmd_source_epoch=source_epochs[1];d.p125_cmd_group_epoch=epochs[0];
        d.p125_cmd_source_base=Word(source_bases[1]);d.p125_cmd_source_end=d.p125_cmd_source_base+128u;
        settle();
    }
    bool custody_rearm_is_held() const {
        return d.fill_arm_valid==2&&!(d.fill_arm_valid&d.fill_arm_ready)&&
               field(d.fill_arm_epoch,32,1)==source_epochs[1]+1&&field(d.fill_arm_awid,8,1)==fill_id;
    }
    void offer_custody_rearm() {
        d.fill_arm_epoch=set_field(d.fill_arm_epoch,32,1,source_epochs[1]+1);
        d.fill_arm_valid=2;
        settle();
        need(custody_rearm_is_held(),"newer B arm was not a real immutable denied old-lender request");
    }
    void no_custody_apply_before_p124() {
        // Do not add successful check counts or change the existing output
        // in the seven inherited modes. An automatic apply is still fatal.
        if(premature_custody_activity())
            need(false,"lender custody changed before genuine separate host authority");
    }

    void observe_custody_predecessor() {
        no_custody_apply_before_p124();
        if(custody_mode==CustodyMode::None||!d.p125_cmd_valid)return;
        const bool prior_pay=d.p124_result_valid&&d.p124_result_ready;
        need(custody_offer_is(custody_tag)&&d.p124_result_valid&&!d.p125_cmd_ready&&!d.p125_busy&&
             !d.p125_fault&&!d.p125_parked&&!d.p125_current_safe&&!custody_p124_payment&&!custody_before&&
             d.p124_result_tag==maintenance_tag&&d.p124_result_slot==1&&
             d.p124_result_source_epoch==source_epochs[1]&&d.p124_result_group_epoch==epochs[0]&&
             d.p124_result_source_base==source_bases[1]&&d.p124_result_source_end==source_bases[1]+128&&
             d.p124_result_status==(custody_apply_case()?0u:3u)&&
             bool(d.p125_actual_prior_book)==(prior_pay&&custody_apply_case()),
             "held or same-edge P124 result accepted admin, or actual custody proof ignored P124 package/status");
        const auto old=lender_image();
        const Quad epochs_raw=Quad(source_epochs[0])|(Quad(source_epochs[1])<<32);
        need(old==LenderImage{3,2,0,3,15,3,0x8080,0x61,2,epochs_raw}&&d.fill_source_write_paid==3&&
             !d.fill_arm_valid&&!d.fill_arm_ready&&!d.p125_lender_taken&&!d.p125_lower_ack_fire&&
             !d.p125_result_valid&&!maintenance_path_visible(),
             "original B was not still loaned/prepared or peer A/its paid ledgers changed before P124 payment");
        if(prior_pay){
            custody_p124_payment=cycles;
            custody_before=old;
            custody_proofs+=unsigned(d.p125_actual_prior_book);
        }else ++custody_before_pay_hold;
    }

    void custody_tick() {
        need(cycles<18000,"bounded selected lender custody phase exceeded simulation budget");
        settle();
        const bool require_safe=!d.fill_arm_valid||(custody_apply_case()&&!custody_paid_result);
        need(custody_before.has_value()&&custody_p124_payment&&maintenance_paid_result&&
             maintenance_results==1&&maintenance_next==maintenance_ops()&&!d.p124_result_valid&&!d.p124_busy&&
             !d.p124_cmd_ready&&!maintenance_path_visible()&&!d.phy_cpl_valid&&!d.p125_actual_prior_book&&
             !d.p125_fault&&!d.p125_parked&&(!require_safe||d.p125_current_safe)&&
             !d.bulk_aw_active&&!d.lease_aw_fire&&!d.lease_w_fire&&!d.lease_b_fire&&
             !d.lease_fill_req_fire&&!d.lease_fill_rsp_fire&&
             d.fill_source_write_paid==3&&d.audit_raw_source_prepared==d.fill_source_prepared,
             "custody lacked consumed P124, current safe genuine lender or untouched protected transport");
        if(custody_apply_case())
            need(custody_rearm_is_held(),
                 "positive lender command/apply/ACK did not coexist with one unchanged denied newer B arm");
        const bool moved=custody_take_at!=0;
        retained_maintenance_fence(moved?1u:3u);
        auto expected=*custody_before;
        if(moved){expected.prepared&=1u;expected.loaned&=1u;expected.failed|=2u;}
        const auto actual=lender_image();
        need(actual==expected,
             "actual selected lender did not make exactly prepared11 to01, loaned10 to00 and failed00 to10");
        if(moved&&!custody_transition_at) {
            need(custody_apply_case()&&cycles==custody_take_at+1&&!d.p125_lower_ack_fire&&!d.p125_result_valid,
                 "raw FAILED_HELD transition was not its own next observation edge before lower acknowledgment");
            custody_transition_at=cycles;
            custody_arm_transition+=unsigned(custody_rearm_is_held());
        }
        // Preserve the same bank map and actual maintenance data model;
        // after the last c8 terminal only autonomous ACT/PRE/REF are legal.
        maintenance_transport();
        const bool cmd=d.p125_cmd_valid&&d.p125_cmd_ready;
        if(cmd) {
            need(custody_apply_case()&&custody_proofs==1&&cycles>custody_p124_payment&&!custody_cmd_at&&
                 custody_offer_is(custody_tag)&&!moved&&!d.p125_lender_taken&&!d.p125_lower_ack_fire&&
                 !d.p125_result_valid,
                 "distinct real P125 host command was accepted without prior OK proof or captured lender too early");
            custody_cmd_at=cycles;
            custody_arm_cmd+=unsigned(custody_rearm_is_held());
        }
        if(!custody_apply_case()) {
            need(custody_offer_is(custody_tag)&&!cmd&&!d.p125_cmd_ready&&!d.p125_busy&&!moved&&
                 !custody_proofs&&!d.p125_lender_taken&&!d.p125_lower_ack_fire&&!d.p125_result_valid&&
                 d.p124_parked&&maintenance_paid_result->status==3&&
                 maintenance_paid_result->masks==std::array<unsigned,6>{3,3,1,0,0,0},
                 "genuinely paid matching P124 upper WRITE error became custody credit despite no current hard fault");
            if(!d.fill_arm_valid)++custody_denied_safe;
        }
        if(d.p125_lender_taken) {
            need(custody_apply_case()&&custody_cmd_at&&custody_cmd_at<cycles&&!cmd&&!moved&&
                 custody_rearm_is_held()&&!d.p125_lower_ack_fire&&!d.p125_result_valid&&
                 actual.prepared==3&&actual.loaned==2&&!actual.failed,
                 "lower actual lender take was repeated, same-edge with host, or lacked its exact old preimage");
            custody_take_at=cycles;
            custody_arm_take+=unsigned(custody_rearm_is_held());
        }
        if(d.p125_lower_ack_fire) {
            need(moved&&custody_transition_at&&custody_transition_at<cycles&&cycles>=custody_take_at+2&&
                 !custody_ack_at&&!d.p125_lender_taken&&!d.p125_result_valid,
                 "actual lower ACK was early, repeated or had no prior raw selected-only transition");
            custody_ack_at=cycles;
            custody_arm_ack+=unsigned(custody_rearm_is_held());
        }

        const bool public_paid=d.p125_result_valid&&d.p125_result_ready;
        if(custody_held)need(d.p125_result_valid,"earned custody result withdrew while public READY was low");
        if(d.p125_result_valid) {
            const CustodyHead got{d.p125_result_tag,d.p125_result_maintenance_tag,d.p125_result_slot,
                d.p125_result_source_epoch,d.p125_result_group_epoch,d.p125_result_source_base,
                d.p125_result_source_end,d.p125_result_status,d.p125_result_before_prepared,
                d.p125_result_after_prepared,d.p125_result_failed_held};
            const CustodyHead want{custody_tag,maintenance_tag,1,source_epochs[1],epochs[0],Word(source_bases[1]),
                Word(source_bases[1]+128),0,3,1,2};
            need(custody_apply_case()&&moved&&custody_ack_at&&custody_ack_at<cycles&&!custody_paid_result&&
                 d.p125_busy&&!d.p125_lender_taken&&!d.p125_lower_ack_fire&&
                 got==want&&(!custody_held||got==*custody_held),
                 "public typed receipt did not preserve old command, original P124 tag and actual lender masks");
            if(public_paid) {
                custody_paid_result=got;
                custody_result_at=cycles;
                custody_held.reset();
            } else {
                custody_held=got;
                ++custody_result_hold;
            }
        }
        d.clk=1;d.eval();++cycles;
        if(cmd)d.p125_cmd_valid=0;
        settle();
    }
    template<class F> void custody_until(F done,const char* message) {
        for(unsigned n=0;n<timeout&&!done();++n)custody_tick();
        need(done(),message);
    }
    void run_custody(const Job& j) {
        need(custody_mode!=CustodyMode::None&&custody_before&&custody_p124_payment&&
             custody_before_pay_hold==hold&&custody_offer_is(custody_tag)&&!d.p124_result_valid&&
             !d.p125_lender_taken&&!d.p125_lower_ack_fire&&!d.p125_result_valid&&
             custody_proofs==unsigned(custody_apply_case())&&maintenance_paid_result&&maintenance_results==1,
             "new administrative phase lacked real separate P124 paid success/refusal provenance");
        if(custody_apply_case()) {
            phase="actual selected lender change after separate paid custody command";
            need(maintenance_paid_result->status==0&&
                 maintenance_paid_result->masks==std::array<unsigned,6>{3,3,3,3,3,3},
                 "new administrative apply did not use original verified P124 OK with all masks");
            // This raw offer is deliberately never accepted. It cannot
            // qualify c0 or veto the separately qualified lender transition.
            offer_custody_rearm();
            custody_until([&]{return custody_cmd_at!=0;},"stored P124 OK did not admit exact later custody command");
            custody_until([&]{return custody_take_at!=0;},"accepted command did not take actual selected lender edge");
            custody_until([&]{return custody_ack_at!=0;},"actual selected raw lender change did not produce independent ACK");
            phase="hold earned public custody receipt while historical lease remains";
            custody_until([&]{return bool(d.p125_result_valid);},"ACK did not produce typed custody result");
            for(unsigned n=0;n<hold;++n)custody_tick();
            d.p125_result_ready=1;
            custody_until([&]{return bool(custody_paid_result);},"held typed custody result was not actually paid");
            d.p125_result_ready=0;
            need(custody_result_hold==hold&&custody_p124_payment<custody_cmd_at&&custody_cmd_at<custody_take_at&&
                 custody_take_at<custody_transition_at&&custody_transition_at<custody_ack_at&&custody_ack_at<custody_result_at&&
                 custody_arm_cmd==1&&custody_arm_take==1&&custody_arm_transition==1&&custody_arm_ack==1,
                 "actual P124/command/take/raw/ACK/result order, or denied ARM independence, was not observed");
        } else {
            phase="hold original admin offer after genuine paid upper WRITE error under current-safe pins";
            for(unsigned n=0;n<2*hold;++n)custody_tick();
            need(custody_denied_safe==2*hold&&!custody_cmd_at&&!custody_take_at&&!custody_transition_at&&
                 !custody_ack_at&&!custody_result_at&&!custody_paid_result&&!custody_result_hold&&
                 !custody_arm_cmd&&!custody_arm_take&&!custody_arm_transition&&!custody_arm_ack,
                 "matching WRITE failure produced administrative authority, or current safety was never actually tested");
        }

        phase="prove ordinary source rearm and repeated operations remain denied";
        if(custody_apply_case())offer_custody(custody_tag+1);
        // Keep positive B ARM unchanged. Error denial was first proved
        // without another offered command; only then add its raw ARM check.
        if(!custody_apply_case())offer_custody_rearm();
        offer_maintenance(j,maintenance_tag+1);
        for(unsigned n=0;n<hold;++n) {
            need(custody_offer_is(custody_tag+unsigned(custody_apply_case()))&&
                 !d.p125_cmd_ready&&!d.p125_result_valid&&!d.p125_busy&&
                 !d.p124_cmd_ready&&d.p124_cmd_valid&&!d.p124_result_valid&&
                 d.fill_arm_valid==2&&!d.fill_arm_ready&&!d.fill_release_fire&&!d.loan_release_valid,
                 "selected failed lender escaped to normal release, rearm, or another maintenance/custody command");
            ++custody_rearm_hold;
            ++custody_retry_hold;
            custody_tick();
        }
        need(!custody_held&&custody_rearm_hold==hold&&custody_retry_hold==hold&&
             bool(custody_paid_result)==custody_apply_case()&&
             !upload[0].release_checks&&!upload[1].release_checks&&
             maintenance_writes==2&&maintenance_reads==(custody_apply_case()?2u:0u)&&
             maintenance_errors==unsigned(!custody_apply_case()),
             "new custody phase changed old maintenance/frame accounting or either checked source release");
        const auto now=lender_image();
        const auto& prior=*maintenance_paid_result;
        std::cout<<"PASS dxa_stock_failed_source_lender_custody_"
                 <<(custody_apply_case()?"mounted":"write_error_denied")
                 <<" checks="<<checks<<" cycles="<<cycles
                 <<" p124_status="<<prior.status<<" p124_paid_at="<<custody_p124_payment
                 <<" p124_writes="<<maintenance_writes<<" p124_reads="<<maintenance_reads<<" p124_errors="<<maintenance_errors
                 <<" p124_write_paid="<<prior.masks[1]<<" p124_write_confirmed="<<prior.masks[2]
                 <<" p124_verified="<<prior.masks[5]
                 <<" custody_proof_books="<<custody_proofs<<" admin_predecessor_held="<<custody_before_pay_hold
                 <<" admin_command_at="<<custody_cmd_at<<" admin_commands="<<unsigned(bool(custody_cmd_at))
                 <<" lender_take_at="<<custody_take_at<<" lender_takes="<<unsigned(bool(custody_take_at))
                 <<" lender_transition_at="<<custody_transition_at<<" lower_ack_at="<<custody_ack_at
                 <<" lower_acks="<<unsigned(bool(custody_ack_at))<<" custody_result_at="<<custody_result_at
                 <<" custody_results="<<unsigned(bool(custody_paid_result))<<" custody_result_held="<<custody_result_hold
                 <<" custody_status="<<(custody_paid_result?custody_paid_result->status:0u)
                 <<" bad_write_admin_safe_hold="<<custody_denied_safe
                 <<" denied_arm_at_cmd="<<custody_arm_cmd<<" denied_arm_at_take="<<custody_arm_take
                 <<" denied_arm_at_transition="<<custody_arm_transition<<" denied_arm_at_ack="<<custody_arm_ack
                 <<" lender_prepared_before="<<custody_before->prepared<<" lender_prepared_after="<<now.prepared
                 <<" lender_loaned_before="<<custody_before->loaned<<" lender_loaned_after="<<now.loaned
                 <<" failed_held_before="<<custody_before->failed<<" failed_held_after="<<now.failed
                 <<" retained_write_mask="<<now.write_paid<<" retained_b_paid="<<now.b_paid
                 <<" retained_leases="<<now.live<<" peer_qualified="<<unsigned(d.qualified_source)
                 <<" original_revoked="<<unsigned(d.p123_revoked_source)
                 <<" rearm_held="<<custody_rearm_hold<<" retry_held="<<custody_retry_hold
                 <<" release_a="<<upload[0].release_checks<<" release_b="<<upload[1].release_checks<<'\n';
    }
    void mounted() {
        fill_both();run_job(jobs[0]);'''),
    ("construct exact new mode", r'''    explicit Bench(Mode m,bool probe,MaintenanceMode mm):mode(m),late_probe(probe),maintenance_mode(mm),event(media_events(m)) {''', r'''    explicit Bench(Mode m,bool probe,MaintenanceMode mm,CustodyMode cm)
        :mode(m),late_probe(probe),maintenance_mode(mm),custody_mode(cm),event(media_events(m)) {'''),
    ("new two mounted flags", r'''    MaintenanceMode maintenance_mode=MaintenanceMode::None;
    if(argc==2){''', r'''    MaintenanceMode maintenance_mode=MaintenanceMode::None;
    CustodyMode custody_mode=CustodyMode::None;
    if(argc==2){'''),
    ("preserve all original flags and separate own PHY error denial", r'''        else if(flag=="--p124-upper-write-media-error"){mode=UpperMedia;maintenance_mode=MaintenanceMode::UpperWriteError;}
        else if(flag=="--upper-b-read-media-error")mode=UpperMedia;''', r'''        else if(flag=="--p124-upper-write-media-error"){mode=UpperMedia;maintenance_mode=MaintenanceMode::UpperWriteError;}
        else if(flag=="--p125-custody"){
            mode=UpperMedia;maintenance_mode=MaintenanceMode::Verify;custody_mode=CustodyMode::Apply;
        } else if(flag=="--p125-write-error-denied"){
            mode=UpperMedia;maintenance_mode=MaintenanceMode::UpperWriteError;custody_mode=CustodyMode::DenyWriteError;
        }
        else if(flag=="--upper-b-read-media-error")mode=UpperMedia;'''),
    ("old exception identity is preserved", r'''    try{Bench b(mode,late_probe,maintenance_mode);b.run();return 0;}
    catch(const std::exception& e){
        std::cerr<<"FAIL "<<(maintenance_mode==MaintenanceMode::None?''', r'''    try{Bench b(mode,late_probe,maintenance_mode,custody_mode);b.run();return 0;}
    catch(const std::exception& e){
        std::cerr<<"FAIL "<<(custody_mode!=CustodyMode::None?
            "dxa_stock_failed_source_lender_custody":maintenance_mode==MaintenanceMode::None?'''),
)


def replace_once(text, prior, after, label):
    if text.count(prior) != 1:
        raise ValueError(f"expected one exact projection anchor: {label}")
    return text.replace(prior, after, 1)


def derive(raw):
    if hashlib.sha256(raw).hexdigest() != SOURCE:
        raise ValueError("not the exact projected P124 native stock DV input")
    original = raw.decode("ascii")
    out = original
    for label, old, new in EDITS:
        out = replace_once(out, old, new, label)
    inverse = out
    for label, old, new in reversed(EDITS):
        inverse = replace_once(inverse, new, old, "inverse: " + label)
    if inverse.encode("ascii") != raw:
        raise ValueError("projection does not restore the byte-exact P124 input")
    return out.encode("ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out_dir", type=Path, nargs="?")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check == (args.out_dir is not None):
        parser.error("choose --check or one fresh output directory")
    try:
        out = derive(args.source.read_bytes())
        if args.out_dir is not None:
            args.out_dir.mkdir()
            (args.out_dir / OUTPUT).write_bytes(out)
    except (OSError, UnicodeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps({"input_sha256": SOURCE, "filename": OUTPUT, "bytes": len(out),
                      "sha256": hashlib.sha256(out).hexdigest(), "edits": len(EDITS),
                      "inverse_verified": True}, sort_keys=True))


if __name__ == "__main__":
    main()

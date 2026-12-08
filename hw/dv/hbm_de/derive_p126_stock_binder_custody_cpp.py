#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project P126 mounted binder custody DV from exact generated P125 R2 C++.

The original stock, physical and P125 scoreboards remain intact. Only the
explicit P126 modes continue after a paid, actual P125 result.
"""
import argparse
import hashlib
import json
from pathlib import Path

SOURCE = "4b8393caff9b2fb5dd01c25fad01b898f4fab8ff532613cbaac10213f5cc7cf8"
OUTPUT = "tb_stock_failed_source_binder_custody.cpp"

EDITS = (
    ("exact mounted passive board include", r'''#include "Vtb_dxa_stock_failed_source_lender_custody_top.h"''', r'''#include "Vtb_dxa_stock_failed_source_binder_custody_top.h"'''),
    ("new separate binder cases", r'''enum class CustodyMode { None, Apply, DenyWriteError };''', r'''enum class CustodyMode { None, Apply, DenyWriteError };
enum class BinderMode { None, Apply, DenyBadP125 };'''),
    ("match exact product board model", r'''    Vtb_dxa_stock_failed_source_lender_custody_top d;
    const Mode mode;
    const bool late_probe;
    const MaintenanceMode maintenance_mode;
    const CustodyMode custody_mode;''', r'''    Vtb_dxa_stock_failed_source_binder_custody_top d;
    const Mode mode;
    const bool late_probe;
    const MaintenanceMode maintenance_mode;
    const CustodyMode custody_mode;
    const BinderMode binder_mode;'''),
    ("new actual binder phase ledger", r'''    unsigned custody_arm_cmd=0,custody_arm_take=0,custody_arm_transition=0,custody_arm_ack=0;
    unsigned pre_dcr_write''', r'''    unsigned custody_arm_cmd=0,custody_arm_take=0,custody_arm_transition=0,custody_arm_ack=0;
    struct BinderHead {
        Word tag,prior_tag,maintenance_tag,slot,source_epoch,group_epoch,base,end;
        Quad member_seq;
        unsigned status,before_parked,after_failed;
        bool operator==(const BinderHead& x) const {
            return tag==x.tag&&prior_tag==x.prior_tag&&maintenance_tag==x.maintenance_tag&&slot==x.slot&&
                   source_epoch==x.source_epoch&&group_epoch==x.group_epoch&&base==x.base&&end==x.end&&
                   member_seq==x.member_seq&&status==x.status&&before_parked==x.before_parked&&after_failed==x.after_failed;
        }
    };
    std::optional<LenderImage> binder_lender_before;
    std::optional<BinderHead> binder_held,binder_paid_result;
    unsigned binder_prior_pay_at=0,binder_prior_held=0,binder_books=0,binder_cmd_at=0;
    unsigned binder_take_at=0,binder_transition_at=0,binder_ack_at=0,binder_result_at=0;
    unsigned binder_result_hold=0,binder_denied_prior_hold=0,binder_retry_hold=0,binder_arm_hold=0;
    unsigned pre_dcr_write'''),
    ("legacy stock prefix checks no spontaneous binder effect", r'''            no_custody_apply_before_p124();
            abort_edges();''', r'''            no_custody_apply_before_p124();
            no_binder_apply_before_p125();
            abort_edges();'''),
    ("original c8 phase checks no spontaneous binder effect", r'''        observe_custody_predecessor();
        retained_maintenance_fence();''', r'''        observe_custody_predecessor();
        no_binder_apply_before_p125();
        retained_maintenance_fence();'''),
    ("initialize exclusively new host bundle", r'''        d.p125_cmd_valid=d.p125_result_ready=d.p125_cmd_slot=0;''', r'''        d.p126_cmd_valid=d.p126_result_ready=d.p126_cmd_slot=0;
        d.p126_cmd_tag=d.p126_cmd_prior_tag=d.p126_cmd_maintenance_tag=0;
        d.p126_cmd_source_epoch=d.p126_cmd_group_epoch=d.p126_cmd_source_base=d.p126_cmd_source_end=0;
        d.p126_cmd_member_seq=0;
        d.p125_cmd_valid=d.p125_result_ready=d.p125_cmd_slot=0;'''),
    ("inherited late DCR still cannot offer binder authority", r'''                         &&!d.p125_cmd_ready&&!d.p125_actual_prior_book&&!premature_custody_activity()
                         &&!d.p123_revoke_taken&&!d.p123_ack_fire&&!d.p123_result_valid''', r'''                         &&!d.p125_cmd_ready&&!d.p125_actual_prior_book&&!premature_custody_activity()
                         &&!d.p126_cmd_ready&&!d.p126_actual_prior_book&&!early_binder_activity()
                         &&!d.p123_revoke_taken&&!d.p123_ack_fire&&!d.p123_result_valid'''),
    ("exact first P125 command includes one intentional bad prior tag only in negative", r'''        return d.p125_cmd_valid&&d.p125_cmd_tag==tag&&d.p125_cmd_maintenance_tag==maintenance_tag&&''', r'''        return d.p125_cmd_valid&&d.p125_cmd_tag==tag&&
               d.p125_cmd_maintenance_tag==custody_maintenance_identity()&&'''),
    ("drive no substituted predecessor on normal P125", r'''        d.p125_cmd_valid=1;d.p125_cmd_tag=tag;d.p125_cmd_maintenance_tag=maintenance_tag;''', r'''        d.p125_cmd_valid=1;d.p125_cmd_tag=tag;d.p125_cmd_maintenance_tag=custody_maintenance_identity();'''),
    ("see actual held/paid P125 prior without modifying old arm path", r'''        need(cycles<18000,"bounded selected lender custody phase exceeded simulation budget");
        settle();
        const bool require_safe=''', r'''        need(cycles<18000,"bounded selected lender custody phase exceeded simulation budget");
        settle();
        observe_binder_predecessor();
        const bool require_safe='''),
    ("unchanged visible held ARM required for actual earlier positive take", r'''        if(custody_apply_case())
            need(custody_rearm_is_held(),
                 "positive lender command/apply/ACK did not coexist with one unchanged denied newer B arm");''', r'''        if(custody_apply_case()&&!binder_lender_denial())
            need(custody_rearm_is_held(),
                 "positive lender command/apply/ACK did not coexist with one unchanged denied newer B arm");'''),
    ("real denial must not produce a P125 take", r'''            need(custody_apply_case()&&custody_cmd_at&&custody_cmd_at<cycles&&!cmd&&!moved&&''', r'''            need(custody_apply_case()&&!binder_lender_denial()&&custody_cmd_at&&custody_cmd_at<cycles&&!cmd&&!moved&&'''),
    ("real P125 typed BAD_COMMAND vs original retained apply", r'''            const CustodyHead want{custody_tag,maintenance_tag,1,source_epochs[1],epochs[0],Word(source_bases[1]),
                Word(source_bases[1]+128),0,3,1,2};
            need(custody_apply_case()&&moved&&custody_ack_at&&custody_ack_at<cycles&&!custody_paid_result&&
                 d.p125_busy&&!d.p125_lender_taken&&!d.p125_lower_ack_fire&&''', r'''            const bool bad=binder_lender_denial();
            const CustodyHead want{custody_tag,custody_maintenance_identity(),1,source_epochs[1],epochs[0],
                Word(source_bases[1]),Word(source_bases[1]+128),bad?1u:0u,3,bad?3u:1u,bad?0u:2u};
            const bool causally_ready=bad?custody_cmd_at&&custody_cmd_at<cycles&&!moved&&!custody_ack_at:
                                moved&&custody_ack_at&&custody_ack_at<cycles;
            need(custody_apply_case()&&causally_ready&&!custody_paid_result&&
                 d.p125_busy&&!d.p125_lender_taken&&!d.p125_lower_ack_fire&&'''),
    ("establish paid BAD_COMMAND using the genuine prior positive P124", r'''             "new administrative phase lacked real separate P124 paid success/refusal provenance");
        if(custody_apply_case()) {''', r'''             "new administrative phase lacked real separate P124 paid success/refusal provenance");
        if(binder_lender_denial()) {
            phase="accept real P125 command with only stale maintenance-tag identity";
            need(custody_apply_case()&&maintenance_paid_result->status==0&&
                 maintenance_paid_result->masks==std::array<unsigned,6>{3,3,3,3,3,3}&&
                 custody_maintenance_identity()!=maintenance_paid_result->tag&&
                 !d.fill_arm_valid,
                 "BAD_COMMAND case lacked earlier actual fully verified P124 and one own deliberately wrong tag");
            custody_until([&]{return custody_cmd_at!=0;},"qualifying P124 did not admit real P125 request for a typed refusal");
            custody_until([&]{return bool(d.p125_result_valid);},"bad P125 command did not earn actual denial");
            phase="hold real P125 BAD_COMMAND while matching binder request is visibly refused";
            offer_binder();
            for(unsigned n=0;n<hold;++n)custody_tick();
            d.p125_result_ready=1;
            custody_until([&]{return bool(custody_paid_result);},"host never paid actual typed P125 BAD_COMMAND");
            d.p125_result_ready=0;
            need(custody_result_hold==hold&&custody_paid_result->status==1&&
                 !custody_take_at&&!custody_transition_at&&!custody_ack_at&&
                 !custody_arm_cmd&&!custody_arm_take&&!custody_arm_transition&&!custody_arm_ack,
                 "typed bad P125 command changed the real lender state");
            run_binder(j);
            return;
        }
        if(custody_apply_case()) {'''),
    ("hold fresh binder cmd over actual P125 base receipt", r'''            custody_until([&]{return bool(d.p125_result_valid);},"ACK did not produce typed custody result");
            for(unsigned n=0;n<hold;++n)custody_tick();''', r'''            custody_until([&]{return bool(d.p125_result_valid);},"ACK did not produce typed custody result");
            if(binder_apply_case())offer_binder();
            for(unsigned n=0;n<hold;++n)custody_tick();'''),
    ("separate check starts only after prior positive chronology", r'''                 "actual P124/command/take/raw/ACK/result order, or denied ARM independence, was not observed");
        } else {''', r'''                 "actual P124/command/take/raw/ACK/result order, or denied ARM independence, was not observed");
            if(binder_apply_case()){run_binder(j);return;}
        } else {'''),
    ("append only independent new proof, no replacement of earlier modes", r'''    void mounted() {
        fill_both();run_job(jobs[0]);''', r'''    static constexpr Word binder_tag=0x424e1126;
    bool binder_apply_case() const {return binder_mode==BinderMode::Apply;}
    bool binder_lender_denial() const {return binder_mode==BinderMode::DenyBadP125;}
    Word custody_maintenance_identity() const {
        // Force only the P125 command's earlier tag to disagree; the
        // original independently received P124 status, scope and bytes
        // are preserved. The P125 denial must echo the offered tag.
        return binder_lender_denial()?maintenance_tag^0x01000000u:maintenance_tag;
    }
    bool early_binder_activity() const {
        return d.p126_taken||d.p126_ack_fire||d.p126_result_valid||d.p126_binder_failed_custody;
    }
    void no_binder_apply_before_p125() {
        if(early_binder_activity())
            need(false,"binder entered new custody or returned an answer before distinct qualified host authority");
    }
    bool binder_offer_is(Word tag) const {
        return d.p126_cmd_valid&&d.p126_cmd_tag==tag&&d.p126_cmd_prior_tag==custody_tag&&
               d.p126_cmd_maintenance_tag==custody_maintenance_identity()&&d.p126_cmd_slot==1&&
               d.p126_cmd_source_epoch==source_epochs[1]&&d.p126_cmd_group_epoch==epochs[0]&&
               d.p126_cmd_source_base==source_bases[1]&&d.p126_cmd_source_end==source_bases[1]+128&&
               d.p126_cmd_member_seq==seq_pair(0);
    }
    void offer_binder(Word tag=binder_tag) {
        d.p126_cmd_valid=1;d.p126_cmd_tag=tag;d.p126_cmd_prior_tag=custody_tag;
        d.p126_cmd_maintenance_tag=custody_maintenance_identity();d.p126_cmd_slot=1;
        d.p126_cmd_source_epoch=source_epochs[1];d.p126_cmd_group_epoch=epochs[0];
        d.p126_cmd_source_base=Word(source_bases[1]);d.p126_cmd_source_end=d.p126_cmd_source_base+128u;
        d.p126_cmd_member_seq=seq_pair(0);
        settle();
    }

    void observe_binder_predecessor() {
        no_binder_apply_before_p125();
        if(binder_mode==BinderMode::None||!d.p126_cmd_valid)return;
        const bool paid=d.p125_result_valid&&d.p125_result_ready;
        need(binder_offer_is(binder_tag)&&d.p125_result_valid&&!d.p126_cmd_ready&&!d.p126_busy&&
             !d.p126_fault&&!d.p126_stopped&&!d.p126_current_safe&&
             !binder_prior_pay_at&&!binder_lender_before&&
             d.p125_result_tag==custody_tag&&d.p125_result_maintenance_tag==custody_maintenance_identity()&&
             d.p125_result_slot==1&&d.p125_result_source_epoch==source_epochs[1]&&d.p125_result_group_epoch==epochs[0]&&
             d.p125_result_source_base==source_bases[1]&&d.p125_result_source_end==source_bases[1]+128&&
             d.p125_result_status==(binder_apply_case()?0u:1u)&&d.p125_result_before_prepared==3&&
             d.p125_result_after_prepared==(binder_apply_case()?1u:3u)&&
             d.p125_result_failed_held==(binder_apply_case()?2u:0u)&&
             bool(d.p126_actual_prior_book)==(paid&&binder_apply_case()),
             "held/same-edge P125 receipt accepted binder administration or used the wrong paid predecessor status");
        const auto image=lender_image();
        const Quad epochs_raw=Quad(source_epochs[0])|(Quad(source_epochs[1])<<32);
        const LenderImage expect{binder_apply_case()?1u:3u,binder_apply_case()?0u:2u,
                                 binder_apply_case()?2u:0u,3,15,3,0x8080,0x61,2,epochs_raw};
        need(image==expect&&d.p126_binder_parked&&!d.p126_binder_failed_custody&&d.p126_binder_owned_failed&&
             d.loan_adapter_active&&d.loan_adapter_quarantined&&d.loan_adapter_epoch==epochs[0]&&
             d.selector_route_mask==2&&d.selected_seq==seq_pair(0)&&
             !d.p126_taken&&!d.p126_ack_fire&&!d.p126_result_valid&&!maintenance_path_visible(),
             "new admin command did not wait on its original parked, genuinely owned failed binder and real lender");
        if(paid) {
            binder_prior_pay_at=cycles;
            binder_lender_before=image;
            binder_books+=unsigned(d.p126_actual_prior_book);
        } else ++binder_prior_held;
    }

    void binder_tick() {
        need(cycles<18000,"bounded mounted binder custody phase exhausted its simulation budget");
        settle();
        need(binder_lender_before&&binder_prior_pay_at&&custody_paid_result&&
             maintenance_paid_result&&maintenance_paid_result->status==0&&maintenance_results==1&&
             maintenance_next==maintenance_ops()&&!d.p124_cmd_ready&&!d.p124_result_valid&&!d.p124_busy&&
             !d.p125_cmd_ready&&!d.p125_result_valid&&!d.p125_busy&&!d.p125_lender_taken&&!d.p125_lower_ack_fire&&
             !d.p125_fault&&!d.p125_parked&&!d.p125_actual_prior_book&&!d.p126_actual_prior_book&&
             d.p125_current_safe&&!d.p126_fault&&!d.p126_stopped&&!d.phy_cpl_valid&&!maintenance_path_visible()&&
             !d.bulk_aw_active&&!d.lease_aw_fire&&!d.lease_w_fire&&!d.lease_b_fire&&
             !d.lease_fill_req_fire&&!d.lease_fill_rsp_fire,
             "binder custody crossed prior transport debt or lost authentic retained P124/P125 scope");
        if(binder_apply_case())
            need(custody_rearm_is_held(),"binder custody displaced the already denied newer B arm");
        const bool moved=binder_take_at!=0;
        retained_maintenance_fence(binder_apply_case()?1u:3u);
        need(lender_image()==*binder_lender_before&&d.fill_source_write_paid==3&&d.selector_route_mask==2&&
             d.audit_raw_source_prepared==d.fill_source_prepared&&d.selected_seq==seq_pair(0)&&
             d.loan_adapter_epoch==epochs[0]&&d.p126_binder_owned_failed&&
             bool(d.p126_binder_parked)==!moved&&bool(d.p126_binder_failed_custody)==moved,
             "binder change rewrote its actual owned failure, group/member/route, or either raw lender");
        if(moved&&!binder_transition_at) {
            need(cycles==binder_take_at+1&&!d.p126_ack_fire&&!d.p126_result_valid,
                 "real raw FAILED_CUSTODY transition did not precede independent authorized ACK");
            binder_transition_at=cycles;
        }
        // As in the prior lender proof, reuse the same live memory rows,
        // byte-exact backing and prior c8 ledger. No new data CAS is allowed.
        maintenance_transport();
        const bool cmd=d.p126_cmd_valid&&d.p126_cmd_ready;
        if(cmd) {
            need(binder_apply_case()&&binder_books==1&&binder_prior_pay_at<cycles&&!binder_cmd_at&&
                 binder_offer_is(binder_tag)&&d.p126_current_safe&&!moved&&!d.p126_taken&&!d.p126_ack_fire&&
                 !d.p126_result_valid,
                 "binder admin accepted without older genuine P125 or took binder on its intake edge");
            binder_cmd_at=cycles;
        }
        if(binder_lender_denial()) {
            need(binder_offer_is(binder_tag)&&!cmd&&!d.p126_cmd_ready&&!d.p126_busy&&
                 !moved&&!binder_books&&!d.p126_ack_fire&&!d.p126_result_valid&&
                 custody_paid_result->status==1&&custody_paid_result->before==3&&custody_paid_result->after==3&&
                 custody_paid_result->failed==0&&d.p125_current_safe&&!d.p126_current_safe,
                 "paid mounted P125 BAD_COMMAND or old PARKED binder was mistaken for actual new FAILED_HELD authority");
            if(!d.fill_arm_valid)++binder_denied_prior_hold;
        }
        if(d.p126_taken) {
            need(binder_apply_case()&&binder_cmd_at&&binder_cmd_at<cycles&&!cmd&&!moved&&
                 d.p126_current_safe&&d.p126_binder_parked&&d.p126_binder_owned_failed&&
                 !d.p126_ack_fire&&!d.p126_result_valid,
                 "actual binder apply lacked exact admitted old PARKED state or escaped same-edge suppression");
            binder_take_at=cycles;
        }
        if(d.p126_ack_fire) {
            need(moved&&binder_transition_at&&binder_transition_at<cycles&&cycles>=binder_take_at+2&&
                 !binder_ack_at&&d.p126_current_safe&&!d.p126_taken&&!d.p126_result_valid,
                 "lower ACK lacked a separate earlier actual retained binder state change");
            binder_ack_at=cycles;
        }

        const bool result=d.p126_result_valid&&d.p126_result_ready;
        if(binder_held)need(d.p126_result_valid,"earned binder custody result withdrew under real public backpressure");
        if(d.p126_result_valid) {
            const BinderHead want{binder_tag,custody_tag,maintenance_tag,1,source_epochs[1],epochs[0],
                                  Word(source_bases[1]),Word(source_bases[1]+128),seq_pair(0),0,1,1};
            const BinderHead got{d.p126_result_tag,d.p126_result_prior_tag,d.p126_result_maintenance_tag,
                d.p126_result_slot,d.p126_result_source_epoch,d.p126_result_group_epoch,d.p126_result_source_base,
                d.p126_result_source_end,d.p126_result_member_seq,d.p126_result_status,d.p126_result_before_parked,
                d.p126_result_after_failed_custody};
            need(binder_apply_case()&&moved&&binder_ack_at&&binder_ack_at<cycles&&!binder_paid_result&&
                 d.p126_busy&&!d.p126_taken&&!d.p126_ack_fire&&got==want&&(!binder_held||got==*binder_held),
                 "public typed binder custody lost two predecessor tags, both original member seqs, or settled actual state");
            if(result){binder_paid_result=got;binder_result_at=cycles;binder_held.reset();}
            else {binder_held=got;++binder_result_hold;}
        }
        d.clk=1;d.eval();++cycles;
        if(cmd)d.p126_cmd_valid=0;
        settle();
    }

    template<class F> void binder_until(F done,const char* message) {
        for(unsigned n=0;n<timeout&&!done();++n)binder_tick();
        need(done(),message);
    }
    void run_binder(const Job& j) {
        need(binder_mode!=BinderMode::None&&binder_lender_before&&binder_prior_pay_at&&
             binder_prior_pay_at==custody_result_at&&binder_prior_held==hold&&binder_offer_is(binder_tag)&&
             custody_paid_result&&!d.p125_result_valid&&!early_binder_activity()&&
             binder_books==unsigned(binder_apply_case()),
             "new binder phase lacked exact older paid retained/declined P125 predecessor");
        if(binder_apply_case()) {
            phase="separate admitted host then actual old parked binder change";
            need(custody_paid_result->status==0&&custody_paid_result->before==3&&
                 custody_paid_result->after==1&&custody_paid_result->failed==2,
                 "binder apply lacked actual earlier applied retained lender receipt");
            binder_until([&]{return binder_cmd_at!=0;},"proven exact later binder admin command never accepted");
            binder_until([&]{return binder_take_at!=0;},"admitted binder command did not take actual binder");
            binder_until([&]{return binder_ack_at!=0;},"new observed retained binder state never paid its delayed ACK");
            phase="hold earned real binder custody receipt";
            binder_until([&]{return bool(d.p126_result_valid);},"exact delayed binder ACK did not yield typed result");
            for(unsigned n=0;n<hold;++n)binder_tick();
            d.p126_result_ready=1;
            binder_until([&]{return bool(binder_paid_result);},"held exact public binder custody result never paid");
            d.p126_result_ready=0;
            need(binder_prior_pay_at<binder_cmd_at&&binder_cmd_at<binder_take_at&&
                 binder_take_at<binder_transition_at&&binder_transition_at<binder_ack_at&&
                 binder_ack_at<binder_result_at&&binder_result_hold==hold,
                 "binder proof, host command, raw change, lower ACK and output pay were not distinct real edges");
        } else {
            phase="deny explicit binder command after real paid P125 BAD_COMMAND";
            for(unsigned n=0;n<2*hold;++n)binder_tick();
            need(binder_denied_prior_hold==2*hold&&!binder_cmd_at&&!binder_take_at&&!binder_transition_at&&
                 !binder_ack_at&&!binder_result_at&&!binder_paid_result&&!binder_result_hold,
                 "real paid P125 BAD_COMMAND created binder authority, a state transition, or a synthetic receipt");
        }

        phase="keep exact old bind scope and refuse all normal reuse requests";
        if(binder_apply_case())offer_binder(binder_tag+1);
        else offer_custody_rearm();
        offer_custody(custody_tag+1);
        offer_maintenance(j,maintenance_tag+1);
        for(unsigned n=0;n<hold;++n) {
            need(binder_offer_is(binder_tag+unsigned(binder_apply_case()))&&
                 !d.p126_cmd_ready&&!d.p126_result_valid&&!d.p126_busy&&
                 custody_offer_is(custody_tag+1)&&!d.p125_cmd_ready&&!d.p125_result_valid&&
                 d.p124_cmd_valid&&!d.p124_cmd_ready&&!d.p124_result_valid&&custody_rearm_is_held()&&
                 !d.fill_release_fire&&!d.loan_release_valid&&!d.scope_clear_fire&&!d.group_retire_fire,
                 "retained binder was released, rearmed, or replayed one of its old authorities");
            ++binder_retry_hold;++binder_arm_hold;
            binder_tick();
        }
        need(!binder_held&&binder_arm_hold==hold&&binder_retry_hold==hold&&
             bool(binder_paid_result)==binder_apply_case()&&maintenance_writes==2&&maintenance_reads==2&&
             !maintenance_errors&&!upload[0].release_checks&&!upload[1].release_checks,
             "binder custody disturbed the old paid maintenance and retained sources");
        std::cout<<"PASS dxa_stock_failed_source_binder_custody_"
                 <<(binder_apply_case()?"mounted":"bad_p125_denied")
                 <<" checks="<<checks<<" cycles="<<cycles<<" p124_status="<<maintenance_paid_result->status
                 <<" p125_status="<<custody_paid_result->status<<" p125_result_paid=1 p125_paid_at="<<binder_prior_pay_at
                 <<" p125_takes="<<unsigned(bool(custody_take_at))<<" p125_acks="<<unsigned(bool(custody_ack_at))
                 <<" p125_held="<<binder_prior_held<<" binder_proof_books="<<binder_books
                 <<" admin_commands="<<unsigned(bool(binder_cmd_at))<<" admin_command_at="<<binder_cmd_at
                 <<" binder_takes="<<unsigned(bool(binder_take_at))<<" binder_take_at="<<binder_take_at
                 <<" binder_transition_at="<<binder_transition_at<<" binder_acks="<<unsigned(bool(binder_ack_at))
                 <<" binder_ack_at="<<binder_ack_at<<" binder_results="<<unsigned(bool(binder_paid_result))
                 <<" binder_result_at="<<binder_result_at<<" binder_result_held="<<binder_result_hold
                 <<" binder_status="<<(binder_paid_result?binder_paid_result->status:0u)
                 <<" retained_owned_failure="<<unsigned(d.p126_binder_owned_failed)
                 <<" binder_parked="<<unsigned(d.p126_binder_parked)
                 <<" binder_failed_custody="<<unsigned(d.p126_binder_failed_custody)
                 <<" denied_bad_p125_hold="<<binder_denied_prior_hold
                 <<" raw_prepared="<<unsigned(d.fill_source_prepared)
                 <<" raw_loaned="<<unsigned(d.p125_lender_loaned)<<" raw_failed_held="<<unsigned(d.p125_lender_failed_held)
                 <<" retained_lender_write_mask="<<unsigned(d.fill_source_write_paid_mask)
                 <<" retained_lender_b_paid="<<unsigned(d.fill_source_b_paid)
                 <<" retained_lender_leases="<<unsigned(d.fill_lease_active)
                 <<" retained_adapter_active="<<unsigned(d.loan_adapter_active)
                 <<" retained_adapter_quarantined="<<unsigned(d.loan_adapter_quarantined)
                 <<" retained_group_epoch="<<d.loan_adapter_epoch<<" retained_member_seq="<<Quad(d.selected_seq)
                 <<" retained_route_mask="<<unsigned(d.selector_route_mask)
                 <<" peer_qualified="<<unsigned(d.qualified_source)<<" original_revoked="<<unsigned(d.p123_revoked_source)
                 <<" old_phy_writes="<<maintenance_writes<<" old_phy_reads="<<maintenance_reads
                 <<" arm_held="<<binder_arm_hold<<" retry_held="<<binder_retry_hold
                 <<" release_a="<<upload[0].release_checks<<" release_b="<<upload[1].release_checks<<'\n';
    }
    void mounted() {
        fill_both();run_job(jobs[0]);'''),
    ("explicit optional binder execution", r'''    explicit Bench(Mode m,bool probe,MaintenanceMode mm,CustodyMode cm)
        :mode(m),late_probe(probe),maintenance_mode(mm),custody_mode(cm),event(media_events(m)) {''', r'''    explicit Bench(Mode m,bool probe,MaintenanceMode mm,CustodyMode cm,BinderMode bm)
        :mode(m),late_probe(probe),maintenance_mode(mm),custody_mode(cm),binder_mode(bm),event(media_events(m)) {'''),
    ("new mode initially inert", r'''    CustodyMode custody_mode=CustodyMode::None;
    if(argc==2){''', r'''    CustodyMode custody_mode=CustodyMode::None;
    BinderMode binder_mode=BinderMode::None;
    if(argc==2){'''),
    ("new dedicated argv without alteration to the old nine", r'''        else if(flag=="--upper-b-read-media-error")mode=UpperMedia;''', r'''        else if(flag=="--p126-binder-custody"||flag=="--p126-bad-p125-denied"){
            mode=UpperMedia;maintenance_mode=MaintenanceMode::Verify;custody_mode=CustodyMode::Apply;
            binder_mode=flag=="--p126-binder-custody"?BinderMode::Apply:BinderMode::DenyBadP125;
        }
        else if(flag=="--upper-b-read-media-error")mode=UpperMedia;'''),
    ("preserve inherited diagnostic names", r'''    try{Bench b(mode,late_probe,maintenance_mode,custody_mode);b.run();return 0;}
    catch(const std::exception& e){
        std::cerr<<"FAIL "<<(custody_mode!=CustodyMode::None?''', r'''    try{Bench b(mode,late_probe,maintenance_mode,custody_mode,binder_mode);b.run();return 0;}
    catch(const std::exception& e){
        std::cerr<<"FAIL "<<(binder_mode!=BinderMode::None?"dxa_stock_failed_source_binder_custody":
                                custody_mode!=CustodyMode::None?'''),
)


def replace_once(text, prior, after, label):
    if text.count(prior) != 1:
        raise ValueError(f"expected one exact projection anchor: {label}")
    return text.replace(prior, after, 1)


def derive(raw):
    if hashlib.sha256(raw).hexdigest() != SOURCE:
        raise ValueError("not the exact projected P125 R2 stock DV input")
    original = raw.decode("ascii")
    out = original
    for label, old, new in EDITS:
        out = replace_once(out, old, new, label)
    restored = out
    for label, old, new in reversed(EDITS):
        restored = replace_once(restored, new, old, "inverse: " + label)
    if restored.encode("ascii") != raw:
        raise ValueError("projection failed exact inverse")
    return out.encode("ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out_dir", type=Path, nargs="?")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check == (args.out_dir is not None):
        parser.error("choose --check or one nonexisting output directory")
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

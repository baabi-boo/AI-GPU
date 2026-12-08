#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive passive mounted P128 receipt-detachment DV from exact active P127 C++."""
import argparse
import hashlib
import json
from pathlib import Path


SOURCE = "358e3b772b39d350231cab541ee8f5c3bcbb537cc0df88aea87e117945d256ab"
OUTPUT = "tb_stock_failed_pair_receipt_detachment.cpp"
METHODS = r'''
    static constexpr Word detach_tag=0x44541128;
    bool detach_apply_case() const {return detach_mode==DetachMode::Apply;}
    bool detach_deny_bad_route() const {return detach_mode==DetachMode::DenyBadP127;}
    Word route_binder_identity() const {
        // Alter only the admin's P126 tag. The truly paid P126 APPLIED record
        // and the actual failed/owned binder do not change.
        return detach_deny_bad_route()?binder_tag^0x04000000u:binder_tag;
    }
    CollectorReceipt collector_now() {
        return {raw_terminal(),d.rsp_epoch,d.rsp_success,d.rsp_member_projected,
                 {d.rsp_member_seq[0],d.rsp_member_seq[1]},
                 {d.rsp_member_bytes[0],d.rsp_member_bytes[1]},
                 {d.rsp_member_kind[0],d.rsp_member_kind[1]},
                 {d.rsp_member_status[0],d.rsp_member_status[1]}};
    }
    void no_new_detach_effect() {
        if(d.p128_taken||d.p128_ack_fire||d.p128_detached||d.p128_result_valid)
            need(false,"collector detachment before actual paid route predecessor and separate administration");
    }
    void observe_original_collector(Job* j) {
        if(detach_mode==DetachMode::None)return;
        const bool capture=d.p128_actual_raw_capture||d.p128_actual_member_capture;
        const bool host_pay=d.raw_valid&&d.raw_ready;
        const bool inner_pay=d.p128_actual_inner_rsp_fire;
        if(capture||host_pay||inner_pay||d.p121_abort_commit||d.p121_abort_quiesced) {
            need(j==&jobs[0]&&j->media_error()&&j->host==1,
                 "detachment history did not arise in the real original failed stock group");
        }
        if(d.p128_actual_raw_capture){
            need(!collector_raw_at&&!old_group_host_at&&!bit(d.p128_capture_mask,2),
                 "original native raw was not a single actual previously unowned collector capture");
            collector_raw_at=cycles;
        }
        for(unsigned r=0;r<2;++r)if(bit(d.p128_actual_member_capture,r)) {
            need(!collector_member_at[r]&&!old_group_host_at&&!bit(d.p128_capture_mask,r)&&
                 bit(d.member_accept,r)&&d.member_done_valid[r]&&d.member_done_epoch[r]==j->epoch()&&
                 d.member_done_seq[r]==j->member[r].seq()&&d.member_done_kind[r]==j->kind()&&
                 d.member_done_status[r]==j->status()&&d.member_done_bytes[r]==j->member[r].count(0)&&
                 d.member_done_projected[r],
                 "old member event did not capture its own real checked firmware receipt");
            collector_member_at[r]=cycles;
        }
        if(host_pay) {
            const auto got=collector_now();
            need(!old_group_host_at&&!j->raw&&!old_receipt&&!d.p128_host_paid&&d.p128_inner_rsp_pending&&
                 !inner_pay&&!capture&&collector_raw_at&&collector_raw_at<cycles&&
                 collector_member_at[0]&&collector_member_at[0]<cycles&&
                 collector_member_at[1]&&collector_member_at[1]<cycles&&
                 d.p128_capture_mask==7&&d.p128_actual_member_settled==3&&
                 j->terminal&&got.raw==*j->terminal&&got.raw==expected_terminal(*j)&&
                 got.epoch==j->epoch()&&!got.success&&got.projected==3,
                 "public original host payment did not own the complete actual collected failure");
            for(unsigned r=0;r<2;++r)
                need(got.seq[r]==j->member[r].seq()&&got.kind[r]==j->kind()&&
                     got.status[r]==j->status()&&got.bytes[r]==j->count(2*r)&&got.bytes[r]==32,
                     "original paid group did not preserve its two independently observed firmware tuples");
            old_receipt=got;
            old_capture_mask=d.p128_capture_mask;old_settled_mask=d.p128_actual_member_settled;
            old_group_host_at=cycles;
        }
        if(inner_pay) {
            need(old_group_host_at&&old_group_host_at<cycles&&!old_group_inner_at&&!old_group_withdraw_at&&
                 old_receipt&&j->raw==1&&d.p128_host_paid&&d.p128_inner_rsp_pending&&!d.raw_valid&&
                 !host_pay&&!capture&&d.p128_capture_mask==7&&d.p128_actual_member_settled==3&&
                 collector_now()==*old_receipt,
                 "internal pair response was not a distinct later actual payment of the same held body");
            old_group_inner_at=cycles;
        }
        if(old_group_inner_at&&old_group_inner_at<cycles&&!old_group_withdraw_at&&!d.p128_inner_rsp_pending) {
            need(d.p128_host_paid&&!inner_pay&&!d.raw_valid&&!capture&&d.p128_capture_mask==7&&
                 d.p128_actual_member_settled==3&&collector_now()==*old_receipt,
                 "private pair offer did not actually withdraw while immutable old receipts stayed captured");
            old_group_withdraw_at=cycles;
        }
        if(d.p121_abort_commit) {
            need(!old_abort_at&&old_group_withdraw_at&&old_group_withdraw_at<cycles&&
                 !d.p121_abort_quiesced&&!d.p128_inner_rsp_pending&&!d.raw_valid,
                 "real both-role abort overlapped unresolved original pair receipt");
            old_abort_at=cycles;
        }
        if(d.p121_abort_quiesced&&!old_tombstones_at) {
            need(d.p121_abort_quiesced==3&&old_abort_at&&old_abort_at<cycles&&
                 !d.p121_abort_commit&&d.p128_capture_mask==7&&d.p128_actual_member_settled==3,
                 "real P63 tombstones were not distinct from the common abort and preserved collector");
            old_tombstones_at=cycles;
        }
    }
    bool detach_offer_is(Word tag) const {
        const RouteScope s{d.p128_cmd_slot,d.p128_cmd_source_epoch,d.p128_cmd_group_epoch,d.p128_cmd_source_base,
            d.p128_cmd_source_end,d.p128_cmd_metadata_base,d.p128_cmd_metadata_end,d.p128_cmd_member_seq};
        return d.p128_cmd_valid&&d.p128_cmd_tag==tag&&d.p128_cmd_prior_tag==route_tag&&
               d.p128_cmd_binder_tag==binder_tag&&d.p128_cmd_lender_tag==custody_tag&&
               d.p128_cmd_maintenance_tag==maintenance_tag&&s==route_scope_expected();
    }
    void offer_detach(Word tag=detach_tag) {
        const auto s=route_scope_expected();
        d.p128_cmd_valid=1;d.p128_cmd_tag=tag;d.p128_cmd_prior_tag=route_tag;d.p128_cmd_binder_tag=binder_tag;
        d.p128_cmd_lender_tag=custody_tag;d.p128_cmd_maintenance_tag=maintenance_tag;d.p128_cmd_slot=s.slot;
        d.p128_cmd_source_epoch=s.source_epoch;d.p128_cmd_group_epoch=s.group_epoch;
        d.p128_cmd_source_base=s.source_base;d.p128_cmd_source_end=s.source_end;d.p128_cmd_member_seq=s.member_seq;
        d.p128_cmd_metadata_base=s.metadata_base;d.p128_cmd_metadata_end=s.metadata_end;
        settle();
    }
    void retained_detach_body() {
        need(old_receipt&&old_group_host_at&&old_group_host_at<old_group_inner_at&&
             old_group_inner_at<old_group_withdraw_at&&old_group_withdraw_at<old_abort_at&&
             old_abort_at<old_tombstones_at&&old_tombstones_at<cycles&&
             d.p128_host_paid&&!d.p128_inner_rsp_pending&&!d.p128_actual_inner_rsp_fire&&
             d.p128_source_collected&&d.p128_raw_withdrawn&&d.p128_physical_scope_safe&&
             !d.p128_actual_raw_capture&&!d.p128_actual_member_capture&&!d.raw_valid&&
             !d.terminal_valid&&!d.source_lease_valid&&!d.publish_fire&&!d.role_event_valid&&!d.role_result_valid&&
             !d.source_event_valid&&!d.member_accept&&d.p121_abort_quiesced==3&&
             !d.p121_abort_commit&&abort_results==1&&collector_now()==*old_receipt,
             "changed/fresh original receipt, unresolved private debt, or lost two real endpoint tombstones");
        for(unsigned r=0;r<2;++r)
            need(d.member_lease[r]&&d.member_epoch[r]==old_receipt->epoch&&d.member_seq[r]==old_receipt->seq[r]&&
                 d.member_drained[r]&&d.member_quarantine[r]&&!d.member_done_valid[r]&&!d.legacy_txbar_valid[r]&&
                 !d.stock_bar_fire[r]&&!d.stock_store_valid[r]&&!d.stock_unlock[r]&&!d.gbar_req_valid[r],
                 "detachment touched an actual old member lease, barrier RAM path, or stock receipt");
        need(!d.p120_actual_write&&!d.p120_actual_phase_write&&!d.p120_state_fire&&
             !d.boot_write&&!d.boot_start&&!d.bank_fire&&!d.raw_ready,
             "detachment caused a new stock state/phase write, runtime load or host group retirement");
    }
    void observe_detach_predecessor(bool pay) {
        no_new_detach_effect();
        if(detach_mode==DetachMode::None)return;
        need(d.p128_capture_mask==7&&d.p128_actual_member_settled==3&&!d.p128_cmd_ready&&!d.p128_busy&&
             !d.p128_stopped&&!d.p128_fault&&!d.p128_current_safe&&
             bool(d.p128_actual_prior_book)==(pay&&detach_apply_case()),
             "detach proof/READY escaped held/same-edge P127 payment or used a non-APPLIED predecessor");
        if(!d.p128_cmd_valid)return;
        need(detach_offer_is(detach_tag)&&d.p127_result_valid&&!detach_prior_at&&!detach_saved_scope&&
             !detach_saved_lenders&&d.p127_result_tag==route_tag&&d.p127_result_prior_tag==route_binder_identity()&&
             d.p127_result_lender_tag==custody_tag&&d.p127_result_maintenance_tag==maintenance_tag&&
             d.p127_result_status==(detach_apply_case()?0u:1u)&&
             bool(d.p127_result_before_live)==detach_apply_case()&&
             bool(d.p127_result_after_failed)==detach_apply_case()&&
             bool(d.p127_selector_failed)==detach_apply_case(),
             "P128 request not held beside the exact real earlier P127 report/selector state");
        retained_detach_body();
        if(pay){
            detach_prior_at=cycles;
            detach_saved_scope=route_scope_now();
            detach_saved_lenders=lender_image();
            detach_books+=unsigned(d.p128_actual_prior_book);
        } else ++detach_prior_hold;
    }

    void detach_tick() {
        need(cycles<18000,"bounded mounted receipt detachment exceeded total fixture cycles");
        settle();
        retained_maintenance_fence(1);
        retained_detach_body();
        need(detach_saved_scope&&detach_saved_lenders&&route_paid_result&&detach_prior_at==route_result_at&&
             route_scope_now()==*detach_saved_scope&&route_scope_now()==route_scope_expected()&&
             lender_image()==*detach_saved_lenders&&d.fill_source_write_paid==3&&
             d.audit_raw_source_prepared==d.fill_source_prepared&&custody_rearm_is_held()&&d.selector_route_mask==2&&
             d.p126_binder_failed_custody&&d.p126_binder_owned_failed&&!d.p126_binder_parked&&
             d.loan_adapter_epoch==detach_saved_scope->group_epoch&&d.p125_current_safe&&
             d.p126_current_safe&&d.p127_current_safe&&bool(d.p127_selector_failed)==detach_apply_case()&&
             bool(d.p128_current_safe)==detach_apply_case()&&!d.p125_fault&&!d.p126_fault&&!d.p127_fault&&!d.p128_fault&&
             !d.p125_parked&&!d.p126_stopped&&!d.p127_stopped&&!d.p128_stopped&&
             !d.p124_busy&&!d.p124_result_valid&&!d.p124_cmd_ready&&
             !d.p125_busy&&!d.p125_lender_taken&&!d.p125_lower_ack_fire&&!d.p125_result_valid&&!d.p125_cmd_ready&&
             !d.p126_busy&&!d.p126_taken&&!d.p126_ack_fire&&!d.p126_result_valid&&!d.p126_cmd_ready&&
             !d.p127_busy&&!d.p127_taken&&!d.p127_ack_fire&&!d.p127_result_valid&&!d.p127_cmd_ready&&
             !d.p125_actual_prior_book&&!d.p126_actual_prior_book&&!d.p127_actual_prior_book&&!d.p128_actual_prior_book&&
             !d.bulk_aw_active&&!d.lease_aw_fire&&!d.lease_w_fire&&!d.lease_b_fire&&
             !d.lease_fill_req_fire&&!d.lease_fill_rsp_fire&&
             maintenance_results==1&&maintenance_next==maintenance_ops()&&!maintenance_path_visible()&&!d.phy_cpl_valid,
             "receipt phase changed route, binder, both lender states, or actual old c8/AXI exclusion");

        if(detach_take_at) {
            need(detach_take_at<cycles&&d.p128_detached&&d.p128_capture_mask==0&&d.p128_actual_member_settled==0,
                 "real collector take did not clear all actual raw and member ownership or settled bits");
            if(!detach_transition_at) {
                need(!d.p128_ack_fire&&!d.p128_result_valid,
                     "lower ACK/public result escaped prior independent observation of actual empty collector");
                detach_transition_at=cycles;
            }
        } else {
            need(!d.p128_detached&&d.p128_capture_mask==7&&d.p128_actual_member_settled==3&&
                 !d.p128_ack_fire&&!d.p128_result_valid,
                 "old capture ownership changed before the distinct true lower detachment take");
        }
        maintenance_transport(); // Frozen full backing/guard/PHY accounting; ordinary refresh is permitted.

        const bool cmd=d.p128_cmd_valid&&d.p128_cmd_ready;
        if(cmd) {
            need(detach_apply_case()&&detach_books==1&&detach_prior_at<cycles&&!detach_cmd_at&&
                 detach_offer_is(detach_tag)&&d.p128_current_safe&&
                 !d.p128_taken&&!detach_take_at&&!d.p128_ack_fire&&!d.p128_result_valid,
                 "new admin accept lacked an earlier paid P127 or coincided with lower detachment");
            detach_cmd_at=cycles;
        }
        if(d.p128_taken) {
            need(detach_apply_case()&&detach_cmd_at&&detach_cmd_at<cycles&&!cmd&&!detach_take_at&&
                 d.p128_current_safe&&!d.p128_detached&&!d.p128_ack_fire&&!d.p128_result_valid,
                 "actual collector take preceded the separate qualified admin offer");
            detach_take_at=cycles;
        }
        if(d.p128_ack_fire) {
            need(detach_apply_case()&&detach_take_at&&detach_transition_at&&detach_transition_at<cycles&&
                 !detach_ack_at&&d.p128_current_safe&&!d.p128_taken&&!d.p128_result_valid,
                 "real detachment ACK preceded actual raw/member withdrawal or repeated");
            detach_ack_at=cycles;
        }
        if(detach_deny_bad_route())
            need(detach_offer_is(detach_tag)&&!d.p128_cmd_ready&&!d.p128_busy&&!detach_books&&
                 !detach_cmd_at&&!detach_take_at&&!detach_ack_at&&!d.p128_result_valid&&!d.p128_detached&&
                 route_paid_result->status==1&&!route_paid_result->before_live&&!route_paid_result->after_failed&&
                 route_paid_result->prior_tag==route_binder_identity()&&!d.p127_selector_failed,
                 "genuine paid BAD_COMMAND with live original route supplied false detachment authority");

        const bool paid=d.p128_result_valid&&d.p128_result_ready;
        if(detach_held)need(d.p128_result_valid,"earned collector receipt withdrew while held");
        if(d.p128_result_valid) {
            const RouteScope s{d.p128_result_slot,d.p128_result_source_epoch,d.p128_result_group_epoch,
                d.p128_result_source_base,d.p128_result_source_end,d.p128_result_metadata_base,
                d.p128_result_metadata_end,d.p128_result_member_seq};
            const DetachHead got{d.p128_result_tag,d.p128_result_prior_tag,d.p128_result_binder_tag,
                d.p128_result_lender_tag,d.p128_result_maintenance_tag,s,d.p128_result_status,
                d.p128_result_before_mask,d.p128_result_after_mask};
            const DetachHead want{detach_tag,route_tag,binder_tag,custody_tag,maintenance_tag,route_scope_expected(),0,7,0};
            need(detach_apply_case()&&detach_ack_at&&detach_ack_at<cycles&&d.p128_detached&&
                 d.p128_busy&&!d.p128_ack_fire&&!d.p128_taken&&!detach_paid_result&&got==want&&
                 (!detach_held||got==*detach_held),
                 "held typed detachment result lost exact four prior tags, scope, or checked capture transition");
            if(paid){detach_paid_result=got;detach_result_at=cycles;detach_held.reset();}
            else {detach_held=got;++detach_result_hold;}
        }
        d.clk=1;d.eval();++cycles;
        if(cmd)d.p128_cmd_valid=0;
        settle();
    }

    template<class F> void detach_until(F done,const char* message) {
        for(unsigned n=0;n<timeout&&!done();++n)detach_tick();
        need(done(),message);
    }
    void run_detach(const Job& j) {
        need(detach_mode!=DetachMode::None&&old_receipt&&detach_saved_scope&&detach_saved_lenders&&route_paid_result&&
             detach_prior_at==route_result_at&&detach_prior_hold==hold&&detach_offer_is(detach_tag)&&
             detach_books==unsigned(detach_apply_case())&&!d.p127_result_valid&&!d.p128_taken&&!d.p128_detached&&
             !d.p128_ack_fire&&!d.p128_result_valid,
             "new detachment phase lacked exactly held and actually paid old P127 plus unchanged original collector");
        if(detach_apply_case()) {
            phase="later exact P128 admin then actual pair collector detachment";
            detach_until([&]{return detach_cmd_at!=0;},"separate later exact P128 host admin never accepted");
            detach_until([&]{return detach_take_at!=0;},"real pair collector did not take admitted admin");
            detach_until([&]{return detach_ack_at!=0;},"actual collector-empty observation did not pay lower ACK");
            phase="hold exact new detachment receipt while old receipts and all leases stay intact";
            detach_until([&]{return bool(d.p128_result_valid);},"paid actual pair ACK did not yield typed detachment result");
            for(unsigned n=0;n<hold;++n)detach_tick();
            d.p128_result_ready=1;
            detach_until([&]{return bool(detach_paid_result);},"held exact new detachment result was not actually paid");
            d.p128_result_ready=0;
            need(detach_prior_at<detach_cmd_at&&detach_cmd_at<detach_take_at&&detach_take_at<detach_transition_at&&
                 detach_transition_at<detach_ack_at&&detach_ack_at<detach_result_at&&detach_result_hold==hold,
                 "paid P127, separate command, take, actual empty, ACK and public result were not distinct");
        } else {
            phase="keep original collector after genuine paid P127 BAD_COMMAND and no route move";
            for(unsigned n=0;n<2*hold;++n){detach_tick();++detach_denied_hold;}
            need(detach_denied_hold==2*hold&&!detach_cmd_at&&!detach_take_at&&!detach_transition_at&&
                 !detach_ack_at&&!detach_result_at&&!detach_paid_result&&!detach_result_hold,
                 "bad route predecessor produced detachment work or a fabricated paid result");
        }

        phase="retain old route, original receipt body and both leases against later replay";
        if(detach_apply_case())offer_detach(detach_tag+1);
        offer_route(route_tag+1);
        offer_binder(binder_tag+1);
        offer_custody(custody_tag+1);
        offer_maintenance(j,maintenance_tag+1);
        for(unsigned n=0;n<hold;++n) {
            need(detach_offer_is(detach_tag+unsigned(detach_apply_case()))&&
                 !d.p128_cmd_ready&&!d.p128_result_valid&&!d.p128_busy&&
                 route_offer_is(route_tag+1)&&!d.p127_cmd_ready&&!d.p127_result_valid&&
                 binder_offer_is(binder_tag+1)&&!d.p126_cmd_ready&&!d.p126_result_valid&&
                 custody_offer_is(custody_tag+1)&&!d.p125_cmd_ready&&!d.p125_result_valid&&
                 d.p124_cmd_valid&&!d.p124_cmd_ready&&!d.p124_result_valid&&custody_rearm_is_held(),
                 "detachment, prior custody or lease reopened under held replay or newer B ARM");
            detach_tick();
            ++detach_retry_hold;
        }
        need(detach_retry_hold==hold&&!detach_held&&bool(detach_paid_result)==detach_apply_case()&&
             maintenance_writes==2&&maintenance_reads==2&&!maintenance_errors&&
             !upload[0].release_checks&&!upload[1].release_checks,
             "collector detachment changed actual c8 totals, prior body or ordinary source release");

        const auto old=route_scope_now();
        const auto body=collector_now();
        std::cout<<"PASS dxa_stock_failed_pair_receipt_detachment_"
                 <<(detach_apply_case()?"mounted":"bad_p127_denied")<<" checks="<<checks<<" cycles="<<cycles
                 <<" original_raw_capture_at="<<collector_raw_at
                 <<" original_role0_capture_at="<<collector_member_at[0]<<" original_role2_capture_at="<<collector_member_at[1]
                 <<" original_host_pay_at="<<old_group_host_at<<" original_inner_pay_at="<<old_group_inner_at
                 <<" original_inner_withdraw_at="<<old_group_withdraw_at<<" original_abort_at="<<old_abort_at
                 <<" tombstones_at="<<old_tombstones_at<<" p127_status="<<route_paid_result->status
                 <<" p127_result_paid="<<unsigned(bool(route_paid_result))
                 <<" p127_paid_at="<<detach_prior_at<<" p127_held="<<detach_prior_hold
                 <<" p127_takes="<<unsigned(bool(route_take_at))<<" p127_acks="<<unsigned(bool(route_ack_at))
                 <<" detach_proof_books="<<detach_books<<" admin_commands="<<unsigned(bool(detach_cmd_at))
                 <<" admin_command_at="<<detach_cmd_at<<" detach_takes="<<unsigned(bool(detach_take_at))
                 <<" detach_take_at="<<detach_take_at<<" collector_change_at="<<detach_transition_at
                 <<" detach_acks="<<unsigned(bool(detach_ack_at))<<" detach_ack_at="<<detach_ack_at
                 <<" detach_results="<<unsigned(bool(detach_paid_result))<<" detach_result_at="<<detach_result_at
                 <<" detach_result_held="<<detach_result_hold<<" detach_status="<<(detach_paid_result?detach_paid_result->status:0u)
                 <<" denied_bad_p127_hold="<<detach_denied_hold
                 <<" capture_before="<<old_capture_mask<<" capture_after="<<unsigned(d.p128_capture_mask)
                 <<" settled_before="<<old_settled_mask<<" settled_after="<<unsigned(d.p128_actual_member_settled)
                 <<" collector_detached="<<unsigned(d.p128_detached)<<" retained_tombstones="<<unsigned(d.p121_abort_quiesced)
                 <<" retained_raw_outcome="<<unsigned(d.raw_agg_outcome)<<" retained_raw_status="<<unsigned(d.raw_agg_status)
                 <<" retained_raw_bytes0="<<body.raw.bytes[0]<<" retained_raw_bytes2="<<body.raw.bytes[2]
                 <<" retained_role0_bytes="<<body.bytes[0]<<" retained_role2_bytes="<<body.bytes[1]
                 <<" retained_role0_status="<<body.status[0]<<" retained_role2_status="<<body.status[1]
                 <<" retained_route_failed="<<unsigned(d.p127_selector_failed)
                 <<" retained_route_mask="<<unsigned(d.selector_route_mask)<<" retained_slot="<<old.slot
                 <<" retained_source_epoch="<<old.source_epoch<<" retained_group_epoch="<<old.group_epoch
                 <<" retained_member_seq="<<old.member_seq<<" retained_source_base="<<old.source_base
                 <<" retained_source_end="<<old.source_end<<" retained_meta_base="<<old.metadata_base
                 <<" retained_meta_end="<<old.metadata_end<<" retained_binder_failed="<<unsigned(d.p126_binder_failed_custody)
                 <<" retained_adapter_active="<<unsigned(d.loan_adapter_active)
                 <<" retained_adapter_quarantined="<<unsigned(d.loan_adapter_quarantined)
                 <<" retained_lender_prepared="<<unsigned(d.fill_source_prepared)
                 <<" retained_lender_loaned="<<unsigned(d.p125_lender_loaned)
                 <<" retained_lender_failed_held="<<unsigned(d.p125_lender_failed_held)
                 <<" retained_lender_leases="<<unsigned(d.fill_lease_active)
                 <<" peer_qualified="<<unsigned(d.qualified_source)<<" original_revoked="<<unsigned(d.p123_revoked_source)
                 <<" old_phy_writes="<<maintenance_writes<<" old_phy_reads="<<maintenance_reads
                 <<" retry_held="<<detach_retry_hold<<" release_a="<<upload[0].release_checks
                 <<" release_b="<<upload[1].release_checks<<'\n';
    }
'''
EDITS = (
    ("actual new passive board header",
     '#include "Vtb_dxa_stock_failed_source_route_custody_top.h"',
     '#include "Vtb_dxa_stock_failed_pair_receipt_detachment_top.h"'),
    ("concrete board class",
     "    Vtb_dxa_stock_failed_source_route_custody_top d;",
     "    Vtb_dxa_stock_failed_pair_receipt_detachment_top d;"),
    ("two separate mounted modes",
     "enum class SelectorMode { None, Apply, DenyBadP126 };",
     """enum class SelectorMode { None, Apply, DenyBadP126 };
enum class DetachMode { None, Apply, DenyBadP127 };"""),
    ("unchanged inherited selector mode plus new local mode",
     "    const SelectorMode selector_mode;",
     """    const SelectorMode selector_mode;
    const DetachMode detach_mode;"""),
    ("independent historical and current ledgers",
     "    unsigned route_result_hold=0,route_denied_hold=0,route_arm_hold=0,route_retry_hold=0;",
     r'''    unsigned route_result_hold=0,route_denied_hold=0,route_arm_hold=0,route_retry_hold=0;
    struct CollectorReceipt {
        Native raw;
        Word epoch;
        unsigned success,projected;
        std::array<Word,2> seq,bytes;
        std::array<unsigned,2> kind,status;
        bool operator==(const CollectorReceipt& x) const {
            return raw==x.raw&&epoch==x.epoch&&success==x.success&&projected==x.projected&&
                   seq==x.seq&&bytes==x.bytes&&kind==x.kind&&status==x.status;
        }
    };
    struct DetachHead {
        Word tag,prior_tag,binder_tag,lender_tag,maintenance_tag;
        RouteScope scope;
        unsigned status,before,after;
        bool operator==(const DetachHead& x) const {
            return tag==x.tag&&prior_tag==x.prior_tag&&binder_tag==x.binder_tag&&lender_tag==x.lender_tag&&
                   maintenance_tag==x.maintenance_tag&&scope==x.scope&&status==x.status&&before==x.before&&after==x.after;
        }
    };
    std::optional<CollectorReceipt> old_receipt;
    std::optional<RouteScope> detach_saved_scope;
    std::optional<LenderImage> detach_saved_lenders;
    std::optional<DetachHead> detach_held,detach_paid_result;
    std::array<unsigned,2> collector_member_at{};
    unsigned collector_raw_at=0,old_group_host_at=0,old_group_inner_at=0,old_group_withdraw_at=0;
    unsigned old_abort_at=0,old_tombstones_at=0,old_capture_mask=0,old_settled_mask=0;
    unsigned detach_prior_at=0,detach_prior_hold=0,detach_books=0,detach_cmd_at=0,detach_take_at=0;
    unsigned detach_transition_at=0,detach_ack_at=0,detach_result_at=0,detach_result_hold=0;
    unsigned detach_denied_hold=0,detach_retry_hold=0;'''),
    ("capture actual original events on their own clock edges",
     """            auto* j=active;
            snapshot_scope_edge(j);""",
     """            auto* j=active;
            observe_original_collector(j);
            snapshot_scope_edge(j);"""),
    ("old driver initializes new board inputs inactive",
     "        d.p127_cmd_valid=d.p127_result_ready=d.p127_cmd_slot=0;",
     """        d.p128_cmd_valid=d.p128_result_ready=d.p128_cmd_slot=0;
        d.p128_cmd_tag=d.p128_cmd_prior_tag=d.p128_cmd_binder_tag=d.p128_cmd_lender_tag=d.p128_cmd_maintenance_tag=0;
        d.p128_cmd_source_epoch=d.p128_cmd_group_epoch=d.p128_cmd_source_base=d.p128_cmd_source_end=0;
        d.p128_cmd_metadata_base=d.p128_cmd_metadata_end=0;d.p128_cmd_member_seq=0;
        d.p127_cmd_valid=d.p127_result_ready=d.p127_cmd_slot=0;"""),
    ("no actual pre-route mutation",
     "    void no_new_route_effect() {\n",
     "    void no_new_route_effect() {\n        no_new_detach_effect();\n"),
    ("single changed P126 tag in negative P127 command validation",
     "d.p127_cmd_tag==tag&&d.p127_cmd_prior_tag==binder_tag&&",
     "d.p127_cmd_tag==tag&&d.p127_cmd_prior_tag==route_binder_identity()&&"),
    ("single changed P126 tag in negative P127 command driver",
     "d.p127_cmd_tag=tag;d.p127_cmd_prior_tag=binder_tag;",
     "d.p127_cmd_tag=tag;d.p127_cmd_prior_tag=route_binder_identity();"),
    ("only true P127 success moves selector",
     "            need(route_apply_case()&&route_take_at&&route_take_at<cycles,\n",
     "            need(route_apply_case()&&!detach_deny_bad_route()&&route_take_at&&route_take_at<cycles,\n"),
    ("only true matching P127 command takes lower",
     "            need(route_apply_case()&&route_cmd_at&&route_cmd_at<cycles&&!cmd&&!route_take_at&&!now_failed&&\n",
     "            need(route_apply_case()&&!detach_deny_bad_route()&&route_cmd_at&&route_cmd_at<cycles&&!cmd&&!route_take_at&&!now_failed&&\n"),
    ("typed actual P127 rejection checked alongside unchanged original applied semantics",
     r'''            const RouteHead want{route_tag,binder_tag,custody_tag,maintenance_tag,route_scope_expected(),0,1,1};
            need(route_apply_case()&&now_failed&&route_ack_at&&route_ack_at<cycles&&!route_paid_result&&
                 d.p127_busy&&!d.p127_taken&&!d.p127_ack_fire&&got==want&&(!route_held||got==*route_held),''',
     r'''            const bool denied=detach_deny_bad_route();
            const RouteHead want{route_tag,route_binder_identity(),custody_tag,maintenance_tag,route_scope_expected(),
                                 denied?1u:0u,denied?0u:1u,denied?0u:1u};
            const bool causally_qualified=denied?
                (route_cmd_at&&route_cmd_at<cycles&&!now_failed&&!route_take_at&&!route_transition_at&&!route_ack_at):
                (now_failed&&route_ack_at&&route_ack_at<cycles);
            need(route_apply_case()&&causally_qualified&&!route_paid_result&&
                 d.p127_busy&&!d.p127_taken&&!d.p127_ack_fire&&got==want&&(!route_held||got==*route_held),'''),
    ("paid route observer before actual edge",
     r'''            else {route_held=got;++route_result_hold;}
        }
        d.clk=1;d.eval();++cycles;
        if(cmd)d.p127_cmd_valid=0;''',
     r'''            else {route_held=got;++route_result_hold;}
        }
        observe_detach_predecessor(result);
        d.clk=1;d.eval();++cycles;
        if(cmd)d.p127_cmd_valid=0;'''),
    ("new exact mounted transition and no escrow shortcuts",
     "    template<class F> void route_until(F done,const char* message) {",
     METHODS+"    template<class F> void route_until(F done,const char* message) {"),
    ("true held P127 report before legitimate P128 command eligibility",
     r'''            route_until([&]{return route_take_at!=0;},"accepted admin did not take actual live selector");
            route_until([&]{return route_ack_at!=0;},"observed selector state did not earn delayed actual lower ACK");
            phase="hold earned actual route custody receipt while old scope stays live";
            route_until([&]{return bool(d.p127_result_valid);},"actual lower selector ACK did not make a held result");
            for(unsigned n=0;n<hold;++n)route_tick();''',
     r'''            if(!detach_deny_bad_route()) {
                route_until([&]{return route_take_at!=0;},"accepted admin did not take actual live selector");
                route_until([&]{return route_ack_at!=0;},"observed selector state did not earn delayed actual lower ACK");
            }
            phase=detach_deny_bad_route()?"hold genuine P127 BAD_COMMAND with failed binder and old route unchanged":
                                          "hold earned actual route custody receipt while old scope stays live";
            route_until([&]{return bool(d.p127_result_valid);},"prior route command did not make an actual held result");
            if(detach_mode!=DetachMode::None)offer_detach();
            for(unsigned n=0;n<hold;++n)route_tick();'''),
    ("enter distinct new flows only after completed inherited P127 path",
     r'''            need(route_prior_at<route_cmd_at&&route_cmd_at<route_take_at&&route_take_at<route_transition_at&&
                 route_transition_at<route_ack_at&&route_ack_at<route_result_at&&route_result_hold==hold,
                 "actual earlier binder pay, command, selector change, observed state, ACK and result were not distinct");
        } else {
            phase="deny exact retained route after genuine paid P126 BAD_COMMAND and no actual binder transition";''',
     r'''            if(detach_deny_bad_route()) {
                need(route_prior_at<route_cmd_at&&route_cmd_at<route_result_at&&route_result_hold==hold&&
                     route_paid_result->prior_tag!=binder_tag&&route_paid_result->status==1&&
                     !route_take_at&&!route_transition_at&&!route_ack_at&&!d.p127_selector_failed&&
                     d.p126_binder_failed_custody&&!d.p126_binder_parked&&d.p126_binder_owned_failed,
                     "true P127 BAD_COMMAND changed actual selector or lacked an older paid applied binder");
            } else {
                need(route_prior_at<route_cmd_at&&route_cmd_at<route_take_at&&route_take_at<route_transition_at&&
                     route_transition_at<route_ack_at&&route_ack_at<route_result_at&&route_result_hold==hold,
                     "actual earlier binder pay, command, selector change, observed state, ACK and result were not distinct");
            }
            if(detach_mode!=DetachMode::None){run_detach(j);return;}
        } else {
            phase="deny exact retained route after genuine paid P126 BAD_COMMAND and no actual binder transition";'''),
    ("bench passes new explicit mode without changing old argv",
     r'''    explicit Bench(Mode m,bool probe,MaintenanceMode mm,CustodyMode cm,BinderMode bm,SelectorMode sm)
        :mode(m),late_probe(probe),maintenance_mode(mm),custody_mode(cm),binder_mode(bm),selector_mode(sm),event(media_events(m)) {''',
     r'''    explicit Bench(Mode m,bool probe,MaintenanceMode mm,CustodyMode cm,BinderMode bm,SelectorMode sm,DetachMode dm)
        :mode(m),late_probe(probe),maintenance_mode(mm),custody_mode(cm),binder_mode(bm),selector_mode(sm),
         detach_mode(dm),event(media_events(m)) {'''),
    ("preserve opt-out default in existing thirteen modes",
     "    SelectorMode selector_mode=SelectorMode::None;",
     """    SelectorMode selector_mode=SelectorMode::None;
    DetachMode detach_mode=DetachMode::None;"""),
    ("new exact two CLI modes",
     '        else if(flag=="--p127-route-custody"||flag=="--p127-bad-p126-denied"){',
     r'''        else if(flag=="--p128-receipt-detachment"||flag=="--p128-bad-p127-denied"){
            mode=UpperMedia;maintenance_mode=MaintenanceMode::Verify;custody_mode=CustodyMode::Apply;
            binder_mode=BinderMode::Apply;selector_mode=SelectorMode::Apply;
            detach_mode=flag=="--p128-receipt-detachment"?DetachMode::Apply:DetachMode::DenyBadP127;
        }
        else if(flag=="--p127-route-custody"||flag=="--p127-bad-p126-denied"){'''),
    ("use exact selected mode",
     "    try{Bench b(mode,late_probe,maintenance_mode,custody_mode,binder_mode,selector_mode);b.run();return 0;}",
     "    try{Bench b(mode,late_probe,maintenance_mode,custody_mode,binder_mode,selector_mode,detach_mode);b.run();return 0;}"),
    ("distinct failure prefix while preserving old diagnostics",
     '        std::cerr<<"FAIL "<<(selector_mode!=SelectorMode::None?"dxa_stock_failed_source_route_custody":',
     r'''        std::cerr<<"FAIL "<<(detach_mode!=DetachMode::None?"dxa_stock_failed_pair_receipt_detachment":
                            selector_mode!=SelectorMode::None?"dxa_stock_failed_source_route_custody":'''),
)


def project(raw):
    if hashlib.sha256(raw).hexdigest()!=SOURCE:
        raise ValueError("unexpected exact P127 mounted driver")
    text=raw.decode("utf-8")
    for role,old,new in EDITS:
        if old==new or text.count(old)!=1:
            raise ValueError("nonunique/non-effective P128 driver anchor: "+role)
        text=text.replace(old,new,1)
    inverse=text
    for role,old,new in reversed(EDITS):
        if inverse.count(new)!=1:
            raise ValueError("nonunique P128 driver inverse: "+role)
        inverse=inverse.replace(new,old,1)
    if inverse.encode("utf-8")!=raw:
        raise ValueError("exact original P127 driver inverse failed")
    return text.encode("utf-8")


def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument("source",type=Path)
    p.add_argument("out",type=Path,nargs="?")
    p.add_argument("--check",action="store_true")
    a=p.parse_args()
    if a.check==(a.out is not None):
        p.error("provide a new output directory or --check")
    body=project(a.source.read_bytes())
    if a.out is not None:
        a.out.mkdir()
        with (a.out/OUTPUT).open("xb") as f:
            f.write(body)
    print(json.dumps({"input_sha256":SOURCE,"filename":OUTPUT,"bytes":len(body),"edits":len(EDITS),
                      "inverse_verified":True,"sha256":hashlib.sha256(body).hexdigest()},sort_keys=True))


if __name__=="__main__":
    main()

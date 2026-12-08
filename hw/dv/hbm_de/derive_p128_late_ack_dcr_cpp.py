#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project a distinct P128 sealed-DCR ACK-cut case from exact active DV."""
import argparse
import hashlib
import json
from pathlib import Path


SOURCE = "1c5e0d2ecc28edc6ee1c46d0b12b8a97e040d81c37a350f6736c7ccbf04e83b5"
PROBE = r'''
    void detach_late_ack_dcr() {
        phase="observe actual empty collector and otherwise payable P128 ACK before sealed DCR";
        detach_until([&]{return bool(d.p128_ack_fire);},
                     "late DCR probe never exposed the otherwise payable real P128 collector ACK");
        settle();
        retained_maintenance_fence(1);
        retained_detach_body();
        need(detach_saved_scope&&detach_saved_lenders&&route_paid_result&&route_paid_result->status==0&&
             detach_books==1&&detach_prior_at==route_result_at&&detach_prior_at<detach_cmd_at&&
             detach_cmd_at<detach_take_at&&detach_take_at<detach_transition_at&&detach_transition_at<cycles&&
             !detach_ack_at&&!detach_result_at&&!detach_paid_result&&!detach_held&&d.p128_ack_fire&&
             d.p128_busy&&d.p128_current_safe&&d.p128_physical_scope_safe&&!d.p128_taken&&!d.p128_result_valid&&
             !d.p128_cmd_valid&&!d.p128_cmd_ready&&!d.p128_result_ready&&!d.p128_actual_prior_book&&
             d.p128_detached&&d.p128_capture_mask==0&&d.p128_actual_member_settled==0&&
             !d.tile_faults&&!d.p128_stopped&&!d.dcr_valid[0]&&!d.dcr_valid[1],
             "probe lacked actual earlier P127 pay, empty collector, or payable and still unpaid ACK");

        const auto unchanged = [&] {
            need(old_receipt&&collector_now()==*old_receipt&&d.p128_detached&&d.p128_capture_mask==0&&
                 d.p128_actual_member_settled==0&&d.p128_host_paid&&!d.p128_inner_rsp_pending&&
                 !d.p128_actual_inner_rsp_fire&&!d.p128_actual_raw_capture&&!d.p128_actual_member_capture&&
                 d.p128_source_collected&&d.p128_raw_withdrawn&&!d.raw_valid&&!d.raw_ready&&!d.terminal_valid&&
                 !d.source_lease_valid&&!d.role_event_valid&&!d.role_result_valid&&!d.source_event_valid&&
                 !d.p121_abort_commit&&d.p121_abort_quiesced==3&&d.tile_sealed==3&&d.group_quarantined,
                 "late sealed DCR restored collector ownership, changed a paid body, or lost real endpoint tombstones");
            need(route_scope_now()==*detach_saved_scope&&route_scope_now()==route_scope_expected()&&
                 d.p127_selector_failed&&d.selector_route_mask==2&&d.scope_valid&&d.scope_live&&d.lease_active&&
                 d.loan_adapter_active&&d.loan_adapter_quarantined&&d.loan_adapter_epoch==detach_saved_scope->group_epoch&&
                 d.p126_binder_failed_custody&&!d.p126_binder_parked&&d.p126_binder_owned_failed&&
                 lender_image()==*detach_saved_lenders&&d.fill_lease_active==3&&d.fill_source_write_paid==3&&
                 d.audit_raw_source_prepared==d.fill_source_prepared&&custody_rearm_is_held()&&
                 d.qualified_source==1&&d.p123_revoked_source==2&&d.p123_audit_record_live==3&&
                 field(d.qualified_epoch,32,0)==source_epochs[0]&&
                 field(d.p123_audit_record_epoch,32,0)==source_epochs[0]&&
                 field(d.p123_audit_record_epoch,32,1)==source_epochs[1]&&
                 d.p122_disposed&&d.snapshot_scope_active&&d.snapshot_media_error&&!d.snapshot_valid_mask,
                 "late sealed DCR altered the retained original route, binder, lenders, peer or snapshot");
            need(!d.control_take[0]&&!d.control_take[1]&&!d.submit_ready&&!d.host_bind_fire&&
                 !d.scope_reserve_fire&&!d.route_joint_fire&&!d.scope_clear_fire&&!d.group_retire_fire&&
                 !d.loan_valid&&!d.loan_release_valid&&!d.fill_release_fire&&!d.audit_checked_release_fire&&
                 !d.lease_aw_fire&&!d.lease_w_fire&&!d.lease_b_fire&&!d.lease_fill_req_fire&&!d.lease_fill_rsp_fire&&
                 !d.p124_result_valid&&!d.p125_lender_taken&&!d.p125_lower_ack_fire&&!d.p125_result_valid&&
                 !d.p126_taken&&!d.p126_ack_fire&&!d.p126_result_valid&&
                 !d.p127_taken&&!d.p127_ack_fire&&!d.p127_result_valid&&
                 !d.p128_taken&&!d.p128_ack_fire&&!d.p128_result_valid&&!d.p128_cmd_valid&&!d.p128_cmd_ready&&
                 !d.p128_actual_prior_book&&!d.p120_actual_write&&!d.p120_actual_phase_write&&!d.p120_state_fire&&
                 !d.boot_write&&!d.boot_start&&!d.bank_fire&&!d.publish_fire&&!d.phy_cpl_valid&&!maintenance_path_visible(),
                 "late ACK cut allowed DCR/duplicate pay, new work, or normal release");
            for(unsigned r=0;r<2;++r)
                need(d.member_lease[r]&&d.member_epoch[r]==old_receipt->epoch&&d.member_seq[r]==old_receipt->seq[r]&&
                     d.member_drained[r]&&d.member_quarantine[r]&&!d.member_done_valid[r]&&!d.legacy_txbar_valid[r]&&
                     !d.stock_bar_fire[r]&&!d.stock_store_valid[r]&&!d.stock_unlock[r]&&!d.gbar_req_valid[r]&&
                     !d.i_req_valid[r]&&!d.d_req_valid[r]&&!d.i_rsp_valid[r]&&!d.d_rsp_valid[r],
                     "late ACK cut touched actual member/barrier or I/D paths");
            // Exactly the original read-only backing ledger after prior c8 work;
            // a real no-token autonomous REF is not a new data transaction.
            maintenance_transport();
        };

        const unsigned challenge_cycle=cycles;
        phase="real sealed role0 DCR vetoes otherwise payable P128 ACK before any sticky diagnostic";
        d.dcr_valid[0]=1;d.dcr_write[0]=0;d.dcr_addr[0]=0;d.dcr_data[0]=0;d.eval();
        need(!d.clk&&d.dcr_valid[0]&&!d.dcr_valid[1]&&!d.tile_faults&&!d.p128_stopped&&
             !d.p128_physical_scope_safe&&!d.p128_current_safe&&!d.p128_ack_fire&&!d.p128_result_valid&&
             !d.control_take[0]&&!d.control_take[1],
             "current sealed role0 DCR did not suppress actual P128 ACK before sticky fault");
        unchanged();
        d.clk=1;d.eval();++cycles;d.dcr_valid[0]=0;settle();

        phase="STOP preserves emptied collector, old immutable body and all retained leases";
        for(unsigned n=0;n<hold+4;++n) {
            need(d.tile_faults&&d.p128_stopped&&!d.p128_current_safe&&!d.p128_busy&&
                 !d.dcr_valid[0]&&!d.dcr_valid[1],
                 "real sealed-owner fault/STOP missing after the unaccepted current DCR");
            // An already offered lower ACK can remain VALID. STOP never pays it;
            // a subsequent protocol diagnosis is not a rollback or a real receipt.
            unchanged();
            d.clk=1;d.eval();++cycles;settle();
        }
        need(d.p128_stopped&&!d.p128_ack_fire&&!d.p128_result_valid&&!detach_ack_at&&!detach_result_at&&
             !detach_paid_result&&!detach_held&&maintenance_writes==2&&maintenance_reads==2&&!maintenance_errors&&
             !upload[0].release_checks&&!upload[1].release_checks&&collector_now()==*old_receipt,
             "blocked ACK or earlier modeled work was falsely credited or changed");
        std::cout<<"PASS dxa_stock_failed_pair_receipt_detachment_late_ack_dcr"
                 <<" checks="<<checks<<" cycles="<<cycles<<" challenge_cycle="<<challenge_cycle
                 <<" original_host_pay_at="<<old_group_host_at<<" original_inner_pay_at="<<old_group_inner_at
                 <<" original_inner_withdraw_at="<<old_group_withdraw_at
                 <<" p127_paid_at="<<detach_prior_at<<" detach_cmd_at="<<detach_cmd_at
                 <<" detach_take_at="<<detach_take_at<<" collector_change_at="<<detach_transition_at
                 <<" prospective_ack=1 real_sealed_dcr_offer=1 control_take=0 raw_veto_before_sticky=1"
                 <<" stopped="<<unsigned(d.p128_stopped)<<" detach_ack_pay=0 public_result=0"
                 <<" capture_before="<<old_capture_mask<<" capture_after="<<unsigned(d.p128_capture_mask)
                 <<" settled_before="<<old_settled_mask<<" settled_after="<<unsigned(d.p128_actual_member_settled)
                 <<" retained_tombstones="<<unsigned(d.p121_abort_quiesced)
                 <<" retained_raw_status="<<unsigned(d.raw_agg_status)
                 <<" retained_role0_bytes="<<old_receipt->bytes[0]<<" retained_role2_bytes="<<old_receipt->bytes[1]
                 <<" retained_route_failed="<<unsigned(d.p127_selector_failed)
                 <<" retained_binder_failed="<<unsigned(d.p126_binder_failed_custody)
                 <<" retained_leases="<<unsigned(d.fill_lease_active)<<" peer_qualified="<<unsigned(d.qualified_source)
                 <<" original_revoked="<<unsigned(d.p123_revoked_source)<<" quiet_tail="<<(hold+4)
                 <<" release_a="<<upload[0].release_checks<<" release_b="<<upload[1].release_checks<<'\n';
    }
'''
POINT = "    template<class F> void detach_until(F done,const char* message) {"
BRANCH = '            detach_until([&]{return detach_ack_at!=0;},"actual collector-empty observation did not pay lower ACK");'
MODE = '        else if(flag=="--p128-receipt-detachment"||flag=="--p128-bad-p127-denied"){'
EDITS = (
    ("distinct diagnostic mode",
     "enum class DetachMode { None, Apply, DenyBadP127 };",
     "enum class DetachMode { None, Apply, DenyBadP127, LateAckDcr };"),
    ("keep exact ordinary positive setup",
     "    bool detach_apply_case() const {return detach_mode==DetachMode::Apply;}",
     "    bool detach_apply_case() const {return detach_mode==DetachMode::Apply||detach_mode==DetachMode::LateAckDcr;}"),
    ("prospective real later ACK",
     POINT,PROBE+POINT),
    ("branch strictly before actual ACK pay",
     BRANCH,'''            if(detach_mode==DetachMode::LateAckDcr) {
                detach_late_ack_dcr();
                return;
            }
'''+BRANCH),
    ("new separate argv only",
     MODE,'''        else if(flag=="--p128-late-ack-dcr"){
            mode=UpperMedia;maintenance_mode=MaintenanceMode::Verify;custody_mode=CustodyMode::Apply;
            binder_mode=BinderMode::Apply;selector_mode=SelectorMode::Apply;detach_mode=DetachMode::LateAckDcr;
        }
'''+MODE),
)


def project(raw):
    if hashlib.sha256(raw).hexdigest()!=SOURCE:
        raise ValueError("unexpected exact active P128 C++")
    s=raw.decode("utf-8")
    for role,old,new in EDITS:
        if old==new or s.count(old)!=1:
            raise ValueError("nonunique P128 DCR anchor: "+role)
        s=s.replace(old,new,1)
    restored=s
    for role,old,new in reversed(EDITS):
        if restored.count(new)!=1:
            raise ValueError("nonunique P128 DCR inverse: "+role)
        restored=restored.replace(new,old,1)
    if restored.encode("utf-8")!=raw:
        raise ValueError("P128 DCR inverse did not restore the exact active driver")
    return s.encode("utf-8")


def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument("source",type=Path)
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument("--out",type=Path)
    g.add_argument("--check",action="store_true")
    a=p.parse_args()
    body=project(a.source.read_bytes())
    if a.out is not None:
        with a.out.open("xb") as f:
            f.write(body)
    print(json.dumps({"input_sha256":SOURCE,"sha256":hashlib.sha256(body).hexdigest(),
                      "bytes":len(body),"edits":len(EDITS),"inverse_verified":True},sort_keys=True))


if __name__=="__main__":
    main()

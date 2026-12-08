#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive a separate P127 sealed-DCR ACK-cut fixture from exact active DV."""
import argparse
import hashlib
import json
from pathlib import Path


SOURCE = "358e3b772b39d350231cab541ee8f5c3bcbb537cc0df88aea87e117945d256ab"
PROBE = r"""
    void route_late_ack_dcr() {
        phase="observe real selector mutation and eligible ACK before late sealed DCR";
        route_until([&]{return bool(d.p127_ack_fire);},
                    "late DCR probe never exposed an otherwise payable real selector ACK");
        settle();
        retained_maintenance_fence(1);
        need(route_saved_scope&&route_saved_lenders&&route_books==1&&route_prior_at==binder_result_at&&
             binder_paid_result&&binder_paid_result->status==0&&route_prior_at<route_cmd_at&&
             route_cmd_at<route_take_at&&route_take_at<route_transition_at&&route_transition_at<cycles&&
             !route_ack_at&&!route_result_at&&!route_paid_result&&!route_held&&d.p127_ack_fire&&
             d.p127_busy&&d.p127_current_safe&&!d.p127_taken&&!d.p127_result_valid&&!d.p127_stopped&&
             !d.p127_cmd_valid&&!d.p127_cmd_ready&&!d.p127_result_ready&&!d.p127_actual_prior_book&&
             d.p127_selector_failed&&d.tile_sealed==3&&!d.tile_faults&&!d.dcr_valid[0]&&!d.dcr_valid[1],
             "probe lacked true paid binder predecessor, observed selector change, or eligible unpaid ACK");

        const auto unchanged = [&] {
            need(route_scope_now()==*route_saved_scope&&route_scope_now()==route_scope_expected()&&
                 d.p127_selector_failed&&d.selector_route_mask==2&&d.scope_valid&&d.scope_live&&d.lease_active&&
                 d.loan_adapter_active&&d.loan_adapter_quarantined&&d.loan_adapter_epoch==route_saved_scope->group_epoch&&
                 d.p126_binder_failed_custody&&!d.p126_binder_parked&&d.p126_binder_owned_failed&&
                 lender_image()==*route_saved_lenders&&d.fill_lease_active==3&&d.fill_source_write_paid==3&&
                 d.audit_raw_source_prepared==d.fill_source_prepared&&custody_rearm_is_held()&&
                 d.qualified_source==1&&d.p123_revoked_source==2&&d.p123_audit_record_live==3&&
                 field(d.qualified_epoch,32,0)==source_epochs[0]&&
                 field(d.p123_audit_record_epoch,32,0)==source_epochs[0]&&
                 field(d.p123_audit_record_epoch,32,1)==source_epochs[1]&&
                 d.tile_sealed==3&&d.p121_abort_quiesced==3&&d.p122_disposed&&d.snapshot_scope_active&&
                 d.snapshot_media_error&&!d.snapshot_valid_mask,
                 "late DCR rolled back actual selected custody, original owner/leases, peer or snapshots");
            need(!d.control_take[0]&&!d.control_take[1]&&!d.submit_ready&&!d.host_bind_fire&&
                 !d.scope_reserve_fire&&!d.route_joint_fire&&!d.scope_clear_fire&&!d.group_retire_fire&&
                 !d.loan_valid&&!d.loan_release_valid&&!d.fill_release_fire&&!d.audit_checked_release_fire&&
                 !d.lease_aw_fire&&!d.lease_w_fire&&!d.lease_b_fire&&!d.lease_fill_req_fire&&!d.lease_fill_rsp_fire&&
                 !d.p124_result_valid&&!d.p125_lender_taken&&!d.p125_lower_ack_fire&&!d.p125_result_valid&&
                 !d.p126_taken&&!d.p126_ack_fire&&!d.p126_result_valid&&
                 !d.p127_taken&&!d.p127_ack_fire&&!d.p127_result_valid&&!d.p127_cmd_ready&&
                 !d.phy_cpl_valid&&!maintenance_path_visible(),
                 "sealed DCR, actual ACK, release, or new stock/maintenance traffic escaped the cut");
            for(unsigned r=0;r<2;++r)
                need(d.member_lease[r]&&d.member_epoch[r]==route_saved_scope->group_epoch&&
                     d.member_seq[r]==jobs[0].member[r].seq()&&!d.i_req_valid[r]&&!d.d_req_valid[r]&&
                     !d.i_rsp_valid[r]&&!d.d_rsp_valid[r],
                     "late DCR changed the real member lease or generated ordinary I/D");
            maintenance_transport();  // Same actual quiet guard/PHY ledger, live no-token refresh, full backing.
        };

        const unsigned challenge_cycle=cycles;
        phase="actual sealed DCR vetoes the same prospectively payable selector ACK before the edge";
        // Match the existing sealed-control diagnostic: one raw read offer, not a DCR pay.
        d.dcr_valid[0]=1;d.dcr_write[0]=0;d.dcr_addr[0]=0;d.dcr_data[0]=0;d.eval();
        need(!d.clk&&d.dcr_valid[0]&&!d.dcr_valid[1]&&!d.tile_faults&&!d.p127_stopped&&
             !d.p127_current_safe&&!d.p127_ack_fire&&!d.p127_result_valid&&
             !d.control_take[0]&&!d.control_take[1],
             "current raw sealed DCR did not veto the observed payable selector ACK before sticky fault");
        unchanged();
        d.clk=1;d.eval();++cycles;d.dcr_valid[0]=0;settle();

        phase="late DCR STOP preserves changed selector and both leased sources without a public receipt";
        for(unsigned n=0;n<hold+4;++n) {
            need(d.tile_faults&&d.p127_stopped&&!d.p127_current_safe&&!d.p127_busy&&
                 !d.dcr_valid[0]&&!d.dcr_valid[1],
                 "actual sealed-owner diagnostic/STOP absent after rejected current offer");
            // An extant lower ACK opposed by STOP can raise a later protocol diagnostic.
            unchanged();
            d.clk=1;d.eval();++cycles;settle();
        }
        need(d.p127_stopped&&!d.p127_ack_fire&&!d.p127_result_valid&&!route_ack_at&&!route_result_at&&
             !route_paid_result&&!route_held&&maintenance_writes==2&&maintenance_reads==2&&!maintenance_errors&&
             !upload[0].release_checks&&!upload[1].release_checks,
             "late ACK cut falsely credited a blocked lower/public result or changed prior paid data traffic");
        std::cout<<"PASS dxa_stock_failed_source_route_custody_late_ack_dcr"
                 <<" checks="<<checks<<" cycles="<<cycles<<" challenge_cycle="<<challenge_cycle
                 <<" p126_paid_at="<<route_prior_at<<" route_cmd_at="<<route_cmd_at
                 <<" route_take_at="<<route_take_at<<" route_transition_at="<<route_transition_at
                 <<" prospective_ack=1 real_sealed_dcr_offer=1 control_take=0"
                 <<" raw_veto_before_sticky=1 stopped="<<unsigned(d.p127_stopped)
                 <<" route_ack_pay=0 public_result=0 retained_selector_failed="<<unsigned(d.p127_selector_failed)
                 <<" retained_binder_failed="<<unsigned(d.p126_binder_failed_custody)
                 <<" retained_route_mask="<<unsigned(d.selector_route_mask)
                 <<" retained_leases="<<unsigned(d.fill_lease_active)
                 <<" peer_qualified="<<unsigned(d.qualified_source)
                 <<" original_revoked="<<unsigned(d.p123_revoked_source)
                 <<" quiet_tail="<<(hold+4)<<" release_a="<<upload[0].release_checks
                 <<" release_b="<<upload[1].release_checks<<'\n';
    }
"""
POINT = "    template<class F> void route_until(F done,const char* message) {"
BRANCH = '            route_until([&]{return route_ack_at!=0;},"observed selector state did not earn delayed actual lower ACK");'
MODE = '        else if(flag=="--p127-route-custody"||flag=="--p127-bad-p126-denied"){'
EDITS = (
    ("exact late probe mode",
     "enum class SelectorMode { None, Apply, DenyBadP126 };",
     "enum class SelectorMode { None, Apply, DenyBadP126, LateAckDcr };"),
    ("reuse genuine positive setup",
     "    bool route_apply_case() const {return selector_mode==SelectorMode::Apply;}",
     "    bool route_apply_case() const {return selector_mode==SelectorMode::Apply||selector_mode==SelectorMode::LateAckDcr;}"),
    ("capture the prospective real lower pay", POINT, PROBE+POINT),
    ("branch before taking that lower ACK", BRANCH, """            if(selector_mode==SelectorMode::LateAckDcr) {
                route_late_ack_dcr();
                return;
            }
"""+BRANCH),
    ("distinct diagnostic argv", MODE, """        else if(flag=="--p127-late-ack-dcr"){
            mode=UpperMedia;maintenance_mode=MaintenanceMode::Verify;custody_mode=CustodyMode::Apply;
            binder_mode=BinderMode::Apply;selector_mode=SelectorMode::LateAckDcr;
        }
"""+MODE),
)


def project(raw):
    if hashlib.sha256(raw).hexdigest()!=SOURCE:
        raise ValueError("unexpected exact active P127 C++")
    original=raw.decode("utf-8")
    rendered=original
    for role,old,new in EDITS:
        if rendered.count(old)!=1:
            raise ValueError("nonunique P127 late ACK anchor: "+role)
        rendered=rendered.replace(old,new,1)
    restored=rendered
    for role,old,new in reversed(EDITS):
        if restored.count(new)!=1:
            raise ValueError("nonunique P127 late ACK inverse: "+role)
        restored=restored.replace(new,old,1)
    if restored.encode("utf-8")!=raw:
        raise ValueError("P127 late ACK inverse does not recover active C++")
    return rendered.encode("utf-8")


def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument("source",type=Path)
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument("--out",type=Path)
    g.add_argument("--check",action="store_true")
    a=p.parse_args()
    result=project(a.source.read_bytes())
    if a.out is not None:
        with a.out.open("xb") as f:
            f.write(result)
    print(json.dumps({"input_sha256":SOURCE,"sha256":hashlib.sha256(result).hexdigest(),
                      "bytes":len(result),"edits":len(EDITS),"inverse_verified":True},sort_keys=True))


if __name__=="__main__":
    main()

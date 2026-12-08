#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise real sealed DCR against an otherwise payable binder ACK."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN='8bb83673b1feb9e98300558e2b165ce3d9ba7dc03f789f2e10006ad65e869967'
PROBE=r"""
            if(binder_mode==BinderMode::LateAckDcr) {
                phase="compete actual sealed DCR with eligible binder ACK";
                binder_until([&]{return bool(d.p126_ack_fire);},
                             "late DCR probe lacked a real otherwise payable binder ACK");
                settle();
                need(binder_take_at&&binder_transition_at>binder_take_at&&!binder_ack_at
                     &&d.p126_ack_fire&&d.p126_current_safe&&!d.p126_result_valid&&!d.p126_stopped&&!d.tile_faults
                     &&d.p126_binder_failed_custody&&!d.p126_binder_parked&&d.p126_binder_owned_failed
                     &&d.tile_sealed==3&&!d.dcr_valid[0]&&d.fill_arm_valid==2&&!d.fill_arm_ready
                     &&custody_paid_result&&custody_paid_result->status==0&&binder_prior_pay_at==custody_result_at,
                     "probe omitted distinct actual paid P125 and earlier observed binder transition");
                const unsigned challenge_cycle=cycles;
                d.dcr_valid[0]=1;d.dcr_write[0]=0;d.dcr_addr[0]=0;d.dcr_data[0]=0;d.eval();
                need(!d.control_take[0]&&!d.control_take[1]&&!d.tile_faults
                     &&!d.p126_current_safe&&!d.p126_ack_fire&&!d.p126_result_valid
                     &&!d.p126_taken&&d.p126_binder_failed_custody&&!d.p126_binder_parked,
                     "actual current sealed DCR did not veto the previously eligible binder ACK pre-edge");
                d.clk=1;d.eval();++cycles;d.dcr_valid[0]=0;settle();
                for(unsigned n=0;n<hold+4;++n) {
                    need(d.tile_faults&&d.p126_stopped&&!d.control_take[0]&&!d.control_take[1]
                         &&!d.p126_ack_fire&&!d.p126_result_valid&&!d.p126_taken
                         &&d.p126_binder_failed_custody&&!d.p126_binder_parked&&d.p126_binder_owned_failed
                         &&d.p125_lender_failed_held==2&&d.fill_source_prepared==1&&!d.p125_lender_loaned
                         &&d.fill_lease_active==3&&d.fill_source_b_paid==3&&d.fill_source_write_paid_mask==15
                         &&field(d.fill_lease_epoch,32,0)==source_epochs[0]&&field(d.fill_lease_epoch,32,1)==source_epochs[1]
                         &&d.scope_live&&d.lease_active&&d.loan_adapter_active&&d.loan_adapter_quarantined
                         &&d.p122_disposed&&d.snapshot_valid_mask==0&&d.snapshot_media_error
                         &&d.selected_group_epoch==j.epoch()&&d.selected_source_epoch==j.source_epoch()
                         &&d.p123_audit_record_live==3&&d.qualified_source==1&&d.p123_revoked_source==2
                         &&!d.scope_clear_fire&&!d.fill_release_fire&&!d.loan_release_valid&&!d.group_retire_fire
                         &&!maintenance_path_visible()&&d.fill_arm_valid==2&&!d.fill_arm_ready,
                         "late DCR park lost actual binder custody, peer or retained source/leases");
                    for(unsigned i=0;i<Images;++i)
                        need(backing[i]==((i==BSrc0||i==BSrc1)?maintenance_zero_code():maintenance_preimage[i]),
                             "binder late fault altered earlier modeled verification writes or peer image");
                    d.clk=1;d.eval();++cycles;settle();
                }
                need(!binder_ack_at&&!binder_paid_result&&!binder_result_at,
                     "late binder probe credited an unaccepted lower or public result");
                std::cout<<"PASS dxa_stock_failed_source_binder_custody_late_ack_dcr"
                         <<" checks="<<checks<<" cycles="<<cycles<<" challenge_cycle="<<challenge_cycle
                         <<" actual_prior_p125_paid=1 actual_binder_transition=1 real_sealed_dcr_offer=1 control_take=0"
                         <<" binder_ack_pay=0 public_result=0 binder_failed_custody=1 retained_leases=3\n";
                return;
            }
"""

def project(raw):
    if sha256(raw).hexdigest()!=PIN:raise ValueError('exact active P126 C++ changed')
    s=raw.decode()
    a='enum class BinderMode { None, Apply, DenyBadP125 };'
    b='return binder_mode==BinderMode::Apply;'
    c='            binder_until([&]{return binder_ack_at!=0;},'
    d='        else if(flag=="--p126-binder-custody"||flag=="--p126-bad-p125-denied"){'
    edits=[(a,'enum class BinderMode { None, Apply, DenyBadP125, LateAckDcr };'),
           (b,'return binder_mode==BinderMode::Apply||binder_mode==BinderMode::LateAckDcr;'),
           (c,PROBE+c),
           (d,'''        else if(flag=="--p126-late-ack-dcr"){
            mode=UpperMedia;maintenance_mode=MaintenanceMode::Verify;
            custody_mode=CustodyMode::Apply;binder_mode=BinderMode::LateAckDcr;
        }
'''+d)]
    for x,y in edits:
        if s.count(x)!=1:raise ValueError('nonunique exact P126 DCR extension')
        s=s.replace(x,y,1)
    inv=s
    for x,y in reversed(edits):
        if inv.count(y)!=1:raise ValueError('nonunique inverse P126 DCR')
        inv=inv.replace(y,x,1)
    if inv.encode()!=raw:raise ValueError('P126 late DCR inverse drift')
    return s.encode()

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument('source',type=Path);p.add_argument('out',type=Path)
    a=p.parse_args();body=project(a.source.read_bytes())
    with a.out.open('xb') as f:f.write(body)
    print(sha256(body).hexdigest())
if __name__=='__main__':
    main()

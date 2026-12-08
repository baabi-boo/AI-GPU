#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise real sealed DCR against otherwise acceptable P125 lower ACK."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN='4b8393caff9b2fb5dd01c25fad01b898f4fab8ff532613cbaac10213f5cc7cf8'
PROBE=r"""
            if(custody_mode==CustodyMode::LateAckDcr) {
                phase="compete actual sealed DCR with eligible selected lower ACK";
                custody_until([&]{return bool(d.p125_lower_ack_fire);},
                              "late DCR probe lacked a real otherwise payable lower ACK");
                settle();
                need(custody_take_at&&custody_transition_at>custody_take_at&&!custody_ack_at
                     &&d.p125_lower_ack_fire&&d.p125_current_safe&&!d.p125_result_valid&&!d.p125_parked&&!d.tile_faults
                     &&d.p125_lender_failed_held==2&&!d.p125_lender_loaned&&d.fill_source_prepared==1
                     &&d.tile_sealed==3&&!d.dcr_valid[0]&&d.fill_arm_valid==2&&!d.fill_arm_ready
                     &&maintenance_paid_result&&maintenance_paid_result->status==0&&maintenance_results==1,
                     "late DCR probe missed distinct paid P124 and actual prior lender state write");
                const unsigned challenge_cycle=cycles;
                d.dcr_valid[0]=1;d.dcr_write[0]=0;d.dcr_addr[0]=0;d.dcr_data[0]=0;d.eval();
                need(!d.control_take[0]&&!d.control_take[1]&&!d.tile_faults
                     &&!d.p125_current_safe&&!d.p125_lower_ack_fire&&!d.p125_result_valid
                     &&!d.p125_lender_taken&&d.p125_lender_failed_held==2&&d.fill_source_prepared==1,
                     "actual current sealed DCR did not veto the previously eligible lower ACK pre-edge");
                d.clk=1;d.eval();++cycles;d.dcr_valid[0]=0;settle();
                for(unsigned n=0;n<hold+4;++n) {
                    need(d.tile_faults&&d.p125_parked&&!d.control_take[0]&&!d.control_take[1]
                         &&!d.p125_lower_ack_fire&&!d.p125_result_valid&&!d.p125_lender_taken
                         &&d.p125_lender_failed_held==2&&d.fill_source_prepared==1&&!d.p125_lender_loaned
                         &&d.fill_lease_active==3&&d.fill_source_b_paid==3&&d.fill_source_write_paid_mask==15
                         &&field(d.fill_lease_epoch,32,0)==source_epochs[0]&&field(d.fill_lease_epoch,32,1)==source_epochs[1]
                         &&d.scope_live&&d.lease_active&&d.loan_adapter_active&&d.loan_adapter_quarantined
                         &&d.p122_disposed&&d.snapshot_valid_mask==0&&d.snapshot_media_error
                         &&d.selected_group_epoch==j.epoch()&&d.selected_source_epoch==j.source_epoch()
                         &&d.p123_audit_record_live==3&&d.qualified_source==1&&d.p123_revoked_source==2
                         &&!d.scope_clear_fire&&!d.fill_release_fire&&!d.loan_release_valid&&!d.group_retire_fire
                         &&!maintenance_path_visible()&&d.fill_arm_valid==2&&!d.fill_arm_ready,
                         "late DCR park lost actual selected custody, old payments, peer, or retained lease");
                    for(unsigned i=0;i<Images;++i)
                        need(backing[i]==((i==BSrc0||i==BSrc1)?maintenance_zero_code():maintenance_preimage[i]),
                             "late custody fault changed modeled verified data or peer image");
                    d.clk=1;d.eval();++cycles;settle();
                }
                need(!custody_ack_at&&!custody_paid_result&&!custody_result_at,
                     "late probe credited an unaccepted lower or public receipt");
                std::cout<<"PASS dxa_stock_failed_source_lender_custody_late_ack_dcr"
                         <<" checks="<<checks<<" cycles="<<cycles<<" challenge_cycle="<<challenge_cycle
                         <<" actual_prior_p124_paid=1 actual_lender_transition=1 real_sealed_dcr_offer=1 control_take=0"
                         <<" lower_ack_pay=0 public_result=0 retained_failed_held=2 retained_leases=3\n";
                return;
            }
"""

def project(raw):
    if sha256(raw).hexdigest()!=PIN:
        raise ValueError('exact tested P125 mounted oracle changed')
    s=raw.decode()
    a='enum class CustodyMode { None, Apply, DenyWriteError };'
    b='return custody_mode==CustodyMode::Apply;'
    c='            custody_until([&]{return custody_ack_at!=0;},'
    d='        else if(flag=="--p125-custody"){'
    edits=[(a,'enum class CustodyMode { None, Apply, DenyWriteError, LateAckDcr };'),
           (b,'return custody_mode==CustodyMode::Apply||custody_mode==CustodyMode::LateAckDcr;'),
           (c,PROBE+c),
           (d,'''        else if(flag=="--p125-late-ack-dcr"){
            mode=UpperMedia;maintenance_mode=MaintenanceMode::Verify;custody_mode=CustodyMode::LateAckDcr;
        }
'''+d)]
    for x,y in edits:
        if s.count(x)!=1:
            raise ValueError('nonunique live DCR projection block')
        s=s.replace(x,y,1)
    inv=s
    for x,y in reversed(edits):
        if inv.count(y)!=1:
            raise ValueError('nonunique exact inverse')
        inv=inv.replace(y,x,1)
    if inv.encode()!=raw:
        raise ValueError('P125 test inverse drift')
    return s.encode()

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument('source',type=Path);p.add_argument('out',type=Path)
    a=p.parse_args();body=project(a.source.read_bytes())
    with a.out.open('xb') as f:f.write(body)
    print(sha256(body).hexdigest())

if __name__=='__main__':
    main()

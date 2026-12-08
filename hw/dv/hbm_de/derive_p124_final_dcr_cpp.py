#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Qualify actual current sealed DCR after all four true c8 payments."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN='0147ef99dba6403fc87157b4e9cfc12485d65d34b094a3f121858b0205044799'
PROBE=r"""
        if(maintenance_mode==MaintenanceMode::FinalDcr) {
            phase="compete real sealed DCR with otherwise eligible final success";
            settle();
            need(maintenance_next==4&&maintenance_writes==2&&maintenance_reads==2
                 &&maintenance_native==4&&maintenance_errors==0&&revoke_results==1
                 &&maintenance[3].guard_pay+1==cycles&&d.p124_issue_safe&&d.p124_execution_safe
                 &&!maintenance_path_visible()&&!d.p124_result_valid&&!d.p124_parked&&!d.tile_faults
                 &&d.tile_sealed==3&&!d.dcr_valid[0]&&!d.phy_cpl_valid
                 &&backing[BSrc0]==maintenance_zero_code()&&backing[BSrc1]==maintenance_zero_code(),
                 "final DCR probe needs four genuine guard payments and a later otherwise safe success boundary");
            const unsigned challenge_cycle=cycles;
            d.dcr_valid[0]=1;d.dcr_write[0]=0;d.dcr_addr[0]=0;d.dcr_data[0]=0;d.eval();
            need(!d.control_take[0]&&!d.control_take[1]&&!d.tile_faults
                 &&!d.p124_issue_safe&&!d.p124_execution_safe&&!d.p124_result_valid
                 &&!maintenance_path_visible(),
                 "current real sealed DCR failed to veto prospective maintenance success pre-edge");
            d.clk=1;d.eval();++cycles;d.dcr_valid[0]=0;settle();
            const auto exact_unsafe=[&]{
                return d.p124_result_valid&&d.p124_parked&&d.tile_faults&&d.p124_result_status==2
                    &&d.p124_result_tag==maintenance_tag&&d.p124_result_slot==1
                    &&d.p124_result_source_epoch==j.source_epoch()&&d.p124_result_group_epoch==j.epoch()
                    &&d.p124_result_source_base==source_bases[1]&&d.p124_result_source_end==source_bases[1]+128
                    &&d.p124_result_write_issued_mask==3&&d.p124_result_write_paid_mask==3
                    &&d.p124_result_write_confirmed_mask==3&&d.p124_result_read_issued_mask==3
                    &&d.p124_result_read_paid_mask==3&&d.p124_result_verified_mask==3
                    &&d.scope_live&&d.lease_active&&d.loan_adapter_active&&d.loan_adapter_quarantined
                    &&d.qualified_source==1&&d.p123_revoked_source==2&&d.p123_audit_record_live==3
                    &&field(d.p123_audit_record_epoch,32,0)==source_epochs[0]
                    &&field(d.p123_audit_record_epoch,32,1)==source_epochs[1]
                    &&d.fill_lease_active==3&&d.fill_quarantined==2
                    &&d.p122_disposed&&d.snapshot_valid_mask==0&&d.snapshot_media_error
                    &&!d.control_take[0]&&!d.control_take[1]&&!maintenance_path_visible()
                    &&!d.group_retire_fire&&!d.loan_release_valid&&!d.fill_release_fire&&!d.scope_clear_fire;
            };
            for(unsigned n=0;n<hold;++n) {
                need(exact_unsafe()&&!d.p124_result_ready,
                     "late DCR terminal changed paid progress or original ownership under hold");
                for(unsigned i=0;i<Images;++i)
                    need(backing[i]==((i==BSrc0||i==BSrc1)?maintenance_zero_code():maintenance_preimage[i]),
                         "late current diagnosis rolled back confirmed modeled writes or touched another image");
                d.clk=1;d.eval();++cycles;settle();
            }
            d.p124_result_ready=1;d.eval();
            need(exact_unsafe()&&d.p124_result_ready,"typed unsafe final receipt could not make true public payment");
            d.clk=1;d.eval();++cycles;d.p124_result_ready=0;settle();
            need(!d.p124_result_valid&&!d.p124_cmd_ready&&!maintenance_path_visible()
                 &&d.scope_live&&d.lease_active&&d.fill_lease_active==3&&d.qualified_source==1,
                 "paid late final denial reopened source, command or receipt");
            std::cout<<"PASS dxa_stock_failed_source_window_maintenance_final_dcr"
                     <<" checks="<<checks<<" cycles="<<cycles<<" challenge_cycle="<<challenge_cycle
                     <<" genuine_guards=4 phy_writes=2 phy_reads=2 true_sealed_dcr=1 control_take=0"
                     <<" typed_status=2 write_confirmed=3 read_verified=3 typed_held="<<hold
                     <<" result_paid=1 retained_source=1 no_rollback=1\n";
            return;
        }
"""

def project(raw):
    if sha256(raw).hexdigest()!=PIN:
        raise ValueError('exact P124 primary C++ changed')
    text=raw.decode()
    a='enum class MaintenanceMode { None, Verify, UpperWriteError };'
    b='        phase="hold exact earned c8 typed result under public backpressure";'
    c='        else if(flag=="--p124-upper-write-media-error")'
    edits=[
        (a,'enum class MaintenanceMode { None, Verify, UpperWriteError, FinalDcr };'),
        (b,PROBE+b),
        (c,'        else if(flag=="--p124-final-dcr"){mode=UpperMedia;maintenance_mode=MaintenanceMode::FinalDcr;}\n'+c),
    ]
    for old,new in edits:
        if text.count(old)!=1:
            raise ValueError('nonunique P124 final-check anchor')
        text=text.replace(old,new,1)
    inverse=text
    for old,new in reversed(edits):
        if inverse.count(new)!=1:
            raise ValueError('nonunique final-check inverse')
        inverse=inverse.replace(new,old,1)
    if inverse.encode()!=raw:
        raise ValueError('final-check inverse mismatch')
    return text.encode()

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument('source',type=Path);p.add_argument('out',type=Path)
    a=p.parse_args();body=project(a.source.read_bytes())
    with a.out.open('xb') as f:f.write(body)
    print(sha256(body).hexdigest())

if __name__=='__main__':
    main()

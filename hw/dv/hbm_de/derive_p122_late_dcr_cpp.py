#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Generate a selected late stock-DCR qualification veto probe."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN='65af06c8f2a525755468a1e55d184404655e7a227f9342d78634e73698bb2415'
PROBE=r"""
            phase="real selected sealed role offers DCR on prospective snapshot disposal";
            until([&]{return d.p122_dispose_taken;},
                  "paid P121 abort did not yield otherwise eligible selected disposal");
            settle();
            need(d.p122_dispose_taken&&abort_results==1&&snapshot_error_paid==1
                 &&!d.p122_disposed&&!d.p122_dispose_ack_fire&&!d.p122_result_valid
                 &&d.snapshot_valid_mask==1&&d.tile_sealed==3&&!d.dcr_valid[0]&&!d.tile_faults,
                 "live qualification control lacked an otherwise eligible physical state write");
            const unsigned challenge_cycle=cycles;
            d.dcr_valid[0]=1;d.dcr_write[0]=0;d.dcr_addr[0]=0;d.dcr_data[0]=0;d.eval();
            need(!d.control_take[0]&&!d.control_take[1]&&!d.tile_faults
                 &&!d.p122_dispose_taken&&!d.p122_disposed&&!d.p122_dispose_ack_fire
                 &&!d.p122_result_valid&&d.snapshot_valid_mask==1&&!d.scope_clear_fire&&!d.loan_release_valid,
                 "current actual sealed DCR offer failed to preempt the prospective snapshot write");
            d.clk=1;d.eval();++cycles;
            d.dcr_valid[0]=0;
            settle();
            for(unsigned n=0;n<hold+4;++n){
                need(d.tile_faults&&d.p122_fault&&!d.control_take[0]&&!d.control_take[1]
                     &&!d.p122_dispose_taken&&!d.p122_disposed&&!d.p122_dispose_ack_fire&&!d.p122_result_valid
                     &&d.snapshot_valid_mask==1&&d.snapshot_scope_active&&d.snapshot_media_error
                     &&d.scope_live&&d.lease_active&&d.loan_adapter_active&&d.loan_adapter_quarantined
                     &&d.selected_group_epoch==j.epoch()&&d.selected_source_epoch==j.source_epoch()
                     &&!d.group_retire_fire&&!d.loan_release_valid&&!d.fill_release_fire&&!d.scope_clear_fire
                     &&!d.submit_ready&&!d.snapshot_demand_fire&&!d.snapshot_fill_fire
                     &&!d.stock_unlock[0]&&!d.stock_unlock[1],
                     "real late sealed DCR diagnosis lost snapshot or source fence after withdrawal");
                d.clk=1;d.eval();++cycles;settle();
            }
            need(j.raw==1&&j.decoded_bytes==37&&8*j.banks[0]==32&&8*j.banks[2]==32,
                 "qualified probe missed the earlier real failed-media witness");
            std::cout<<"PASS dxa_stock_snapshot_disposal_late_dcr"
                     <<" checks="<<checks<<" cycles="<<cycles<<" challenge_cycle="<<challenge_cycle
                     <<" sealed_control_offer=1 control_takes=0 sticky_real_tile_fault=1"
                     <<" snapshot_dispose_writes=0 receipt=0 retained_mask=1 retained_source=1\n";
            late_dcr_probe_done=true;
            return;
"""

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('out',type=Path)
    a=p.parse_args()
    original=a.source.read_bytes()
    if sha256(original).hexdigest()!=PIN:
        raise ValueError('exact mounted normal oracle changed')
    text=original.decode('utf-8')
    edits=[]
    def put(old,new):
        nonlocal text
        if text.count(old)!=1:
            raise ValueError('inexact original DCR probe anchor')
        text=text.replace(old,new,1)
        edits.append((old,new))

    anchor='''            until([&]{return abort_results==1;},"host did not pay exact retained execution abort result");
            d.p121_result_ready=0;
'''
    put(anchor,anchor+PROBE)
    put('    bool snapshot_result_held=false;\n',
        '    bool snapshot_result_held=false;\n    bool late_dcr_probe_done=false;\n')
    put('        finish_group(j);verify_members(j);\n',
        '        finish_group(j);\n        if(late_dcr_probe_done) return;\n        verify_members(j);\n')
    put('        fill_both();run_job(jobs[0]);\n',
        '        fill_both();run_job(jobs[0]);\n        if(late_dcr_probe_done) return;\n')
    put('        report(mode==Good?"mounted":mode==AuditMismatch?"upper_b_audit_mismatch":"upper_b_read_media_error");',
        '        need(mode==UpperMedia,"late DCR probe requires the exact modeled media failure");')
    inverse=text
    for before,after in reversed(edits):
        if inverse.count(after)!=1:
            raise ValueError('ambiguous DCR probe inverse')
        inverse=inverse.replace(after,before,1)
    if inverse.encode('utf-8')!=original:
        raise ValueError('DCR probe inverse failed')
    with a.out.open('x') as f:
        f.write(text)
    print(sha256(text.encode('utf-8')).hexdigest())

if __name__=='__main__':
    main()

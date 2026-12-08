#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Generate a separate real orphan-PHY-before-abort directed native probe."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN='caa60c5dd5ab5875a2170b4aa0d8d568fd408ec11955197ffc2744bb7cb28a96'
PROBE=r"""
            phase="real lane3 orphan completion on prospective dual abort edge";
            until([&]{return d.p121_abort_commit;},
                  "both prior applied discards did not yield a genuine eligible abort edge");
            settle();
            need(d.p121_abort_commit&&cancel[0].results==1&&cancel[1].results==1
                 &&!live[3]&&!d.phy_cpl_valid&&!d.phy_protocol_fault&&!d.p121_fault
                 &&!d.p121_abort_quiesced&&!d.p121_abort_ack_fire&&!d.p121_result_valid,
                 "late-fault probe lacked a true otherwise eligible edge and idle real physical lane");
            const unsigned challenge_cycle=cycles;
            d.phy_cpl_valid=8;
            d.phy_cpl_token[3]=0xa5;
            d.phy_cpl_write=0;
            d.phy_cpl_error=0;
            pack(d.phy_cpl_rcode[3],Code{});
            d.eval();
            need(bit(d.phy_cpl_ready,3)&&d.phy_cpl_valid==8&&!d.phy_protocol_fault
                 &&!d.p121_abort_commit&&!d.p121_abort_quiesced&&!d.p121_abort_ack_fire
                 &&!d.p121_result_valid&&!d.group_retire_fire&&!d.loan_release_valid
                 &&!d.fill_release_fire&&!d.scope_clear_fire,
                 "current untagged/orphan real PHY completion did not fence the prospective abort before its sample");
            d.clk=1;d.eval();++cycles;
            // The stock channel, not a verification force, diagnoses the now
            // paid orphan. Remove the malformed test offer but do not reset.
            d.phy_cpl_valid=0;
            settle();
            for(unsigned n=0;n<hold+4;++n) {
                need(d.phy_protocol_fault==8&&d.p121_fault
                     &&!d.p121_abort_commit&&!d.p121_abort_quiesced&&!d.p121_abort_ack_fire
                     &&!d.p121_result_valid&&!d.group_retire_fire&&!d.loan_release_valid
                     &&!d.fill_release_fire&&!d.scope_clear_fire&&!d.submit_ready
                     &&d.lease_active&&d.scope_live&&d.loan_adapter_active
                     &&d.selected_group_epoch==j.epoch()&&d.selected_source_epoch==j.source_epoch()
                     &&d.snapshot_scope_active&&d.snapshot_media_error
                     &&!d.stock_unlock[0]&&!d.stock_unlock[1]&&!d.p120_state_fire&&!d.p120_actual_write&&!d.p120_actual_phase_write,
                     "actual sticky selected-lane fault allowed a later commit or escaped the original fence");
                d.clk=1;d.eval();++cycles;settle();
            }
            need(j.raw==1&&j.decoded_bytes==37&&j.banks[0]*8==32&&j.banks[2]*8==32,
                 "late fault probe did not first execute old real modeled media failure");
            std::cout<<"PASS dxa_stock_abort_late_phy"
                     <<" checks="<<checks<<" cycles="<<cycles
                     <<" challenge_cycle="<<challenge_cycle
                     <<" actual_orphan_paid=1 sticky_phy_fault=8 abort_commits=0 abort_acks=0"
                     <<" abort_results=0 phase_writes=0 source_releases=0 retained_scope=1\n";
            return;
"""

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('out',type=Path)
    args=p.parse_args()
    body=args.source.read_bytes()
    if sha256(body).hexdigest()!=PIN:
        raise ValueError('wrong exact stock P121 driver')
    text=body.decode('utf-8')
    edits=[]
    def put(before,after):
        nonlocal text
        if text.count(before)!=1:
            raise ValueError('wrong probe anchor')
        text=text.replace(before,after,1)
        edits.append((before,after))
    a='            until([&]{return cancel[1].results==1;},"selected role2 discard result did not take");\n            d.p120_result_allow=0;\n'
    put(a,a+PROBE)
    put('        report(mode==Good?"mounted":mode==AuditMismatch?"upper_b_audit_mismatch":"upper_b_read_media_error");',
        '        need(mode==UpperMedia,"late physical probe requires its exact media mode");')
    inverse=text
    for old,new in reversed(edits):
        if inverse.count(new)!=1:
            raise ValueError('probe inverse anchor drift')
        inverse=inverse.replace(new,old,1)
    if inverse.encode('utf-8')!=body:
        raise ValueError('probe inverse mismatch')
    with args.out.open('x') as f:
        f.write(text)
    print(sha256(text.encode('utf-8')).hexdigest())

if __name__=='__main__':
    main()

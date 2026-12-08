#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Extend the exact P122 mounted regression with selected audit revocation checks."""
from hashlib import sha256
from pathlib import Path
import argparse
import re
from derive_p123_stock_audit_revoke_top import OLD, NEW, PUBLIC

TB_OLD='tb_'+OLD.removeprefix('VX_')+'_top'
TB_NEW='tb_'+NEW.removeprefix('VX_')+'_top'
CPP_NAME='tb_stock_failed_audit_revoke.cpp'

def make(raw, expected, edits):
    if sha256(raw).hexdigest()!=expected:
        raise ValueError('wrong frozen verification ancestor')
    out=raw.decode('utf-8')
    for a,b in edits:
        if out.count(a)!=1:
            raise ValueError('nonunique anchor '+a)
        out=out.replace(a,b,1)
    inverse=out
    for a,b in reversed(edits):
        if inverse.count(b)!=1:
            raise ValueError('nonunique inverse '+b[:80])
        inverse=inverse.replace(b,a,1)
    if inverse.encode()!=raw:
        raise ValueError('verification inverse mismatch')
    return out.encode()

FUNCTION="""    void revoke_edges(Job* job,unsigned prior_snapshot_results) {
        const bool activity=d.p123_revoke_taken||d.p123_ack_fire||d.p123_result_valid||d.p123_revoked_source;
        const unsigned wanted=mode==WrongFirst?0u:(d.audit_slot_parked==2&&mode==AuditMismatch?3u:
            ((audit[0].captured==2&&!upload[0].released?1u:0u)|(audit[1].captured==2&&!upload[1].released?2u:0u)));
        (void)wanted;
        need(!d.p123_fault,"revocation diagnosed unexpected original transport");
        if(activity)
            need(job&&job->media_error()&&prior_snapshot_results==1&&d.scope_live&&d.lease_active
                 &&d.p122_disposed&&d.snapshot_valid_mask==0&&d.snapshot_media_error
                 &&d.selected_slot==job->slot()&&d.selected_source_epoch==job->source_epoch()
                 &&d.selected_group_epoch==job->epoch()&&d.p123_audit_record_live==3
                 &&field(d.p123_audit_record_epoch,32,0)==source_epochs[0]
                 &&field(d.p123_audit_record_epoch,32,1)==source_epochs[1]
                 &&d.fill_source_b_paid==3&&d.fill_lease_active==3&&bit(d.fill_source_prepared,0)
                 &&!d.audit_active&&!d.audit_cmd_fire&&!d.audit_rsp_fire
                 &&!d.scope_clear_fire&&!d.fill_release_fire&&!d.loan_release_valid
                 &&!d.group_retire_fire&&!d.route_joint_fire&&!d.scope_reserve_fire&&!d.fill_arm_ready,
                 "audit revoke activity preceded real accepted P122 or changed retained source, peer, or transport");
        if(d.p123_revoke_taken)
            need(revocations==0&&d.qualified_source==3&&!d.p123_revoked_source
                 &&d.audit_slot_transport_fault==2&&!d.p123_ack_fire&&!d.p123_result_valid,
                 "actual lower selected revoke edge failed to preserve pre-edge audit state");
        if(revocations)
            need(d.qualified_source==1&&d.p123_revoked_source==2&&!d.p123_revoke_taken,
                 "actual P111 lower transition did not clear only selected qualification");
        if(d.p123_ack_fire)
            need(revocations==1&&cycles>=revoke_cycle+2&&!revoke_acks&&!d.p123_result_valid,
                 "audit revoke ACK overlapped write or skipped independent post-edge raw mask");
        if(revoke_held)
            need(d.p123_result_valid,"earned revoke result withdrawn under hold");
        if(d.p123_result_valid)
            need(revoke_acks==1&&!revoke_results&&d.p123_result_slot==job->slot()
                 &&d.p123_result_source_epoch==job->source_epoch()&&d.p123_result_group_epoch==job->epoch()
                 &&d.p123_result_source_base==source_bases[job->slot()]
                 &&d.p123_result_source_end==source_bases[job->slot()]+128
                 &&d.p123_result_before_mask==3&&d.p123_result_after_mask==1&&d.p123_result_status==0,
                 "later audit revoke result changed the exact retained selected identity/masks");
        if(d.p123_revoke_taken) { ++revocations; revoke_cycle=cycles; }
        revoke_acks+=unsigned(d.p123_ack_fire);
        revoke_held=d.p123_result_valid&&!d.p123_result_ready;
        revoke_holds+=unsigned(revoke_held);
        revoke_results+=unsigned(d.p123_result_valid&&d.p123_result_ready);
    }

"""
FUNCTION=re.sub(r'        const unsigned wanted=.*?        \(void\)wanted;\n','',FUNCTION,flags=re.S)
base='        const unsigned qualifiers=unsigned(audit[0].qualified&&!upload[0].released)\n                                 |(unsigned(audit[1].qualified&&!upload[1].released)<<1);'
PROBE=r"""            if(late_probe) {
                phase="real sealed DCR competes with exact post-P122 audit revoke";
                until([&]{return d.p123_revoke_taken;},
                      "actual P122 receipt did not yield an otherwise eligible P111 revoke");
                settle();
                need(d.p123_revoke_taken&&snapshot_results==1&&d.p122_disposed&&d.snapshot_valid_mask==0
                     &&d.qualified_source==3&&!d.p123_revoked_source&&!d.p123_ack_fire&&!d.p123_result_valid
                     &&d.tile_sealed==3&&!d.dcr_valid[0]&&!d.tile_faults,
                     "late probe lacked exact otherwise eligible write");
                const unsigned challenge_cycle=cycles;
                d.dcr_valid[0]=1;d.dcr_write[0]=0;d.dcr_addr[0]=0;d.dcr_data[0]=0;d.eval();
                need(!d.control_take[0]&&!d.control_take[1]&&!d.tile_faults
                     &&!d.p123_revoke_taken&&!d.p123_ack_fire&&!d.p123_result_valid
                     &&d.qualified_source==3&&!d.p123_revoked_source,
                     "current real sealed DCR did not preempt same-edge audit revoke");
                d.clk=1;d.eval();++cycles;d.dcr_valid[0]=0;settle();
                for(unsigned n=0;n<hold+4;++n) {
                    need(d.tile_faults&&d.p123_fault&&!d.control_take[0]&&!d.control_take[1]
                         &&!d.p123_revoke_taken&&!d.p123_ack_fire&&!d.p123_result_valid
                         &&d.qualified_source==3&&!d.p123_revoked_source&&d.p123_audit_record_live==3
                         &&d.p122_disposed&&d.snapshot_valid_mask==0&&d.snapshot_media_error
                         &&d.scope_live&&d.lease_active&&d.loan_adapter_active&&d.loan_adapter_quarantined
                         &&d.selected_group_epoch==j.epoch()&&d.selected_source_epoch==j.source_epoch()
                         &&!d.group_retire_fire&&!d.loan_release_valid&&!d.fill_release_fire&&!d.scope_clear_fire,
                         "late DCR did not retain both original audits and old failure fence");
                    d.clk=1;d.eval();++cycles;settle();
                }
                need(j.raw==1&&j.decoded_bytes==37&&8*j.banks[0]==32&&8*j.banks[2]==32,
                     "late DCR probe omitted real earlier media failure witness");
                std::cout<<"PASS dxa_stock_failed_source_audit_revoke_late_dcr"
                         <<" checks="<<checks<<" cycles="<<cycles<<" challenge_cycle="<<challenge_cycle
                         <<" original_p122_paid=1 actual_sealed_dcr_offer=1 control_takes=0"
                         <<" revoke_writes=0 revoke_ack=0 retained_audit_mask=3 retained_source=1\n";
                return;
            }
"""
held="""            phase="hold independently observed failed source audit withdrawal";
            until([&]{return d.p123_result_valid;},"actual P111 qualification write/ACK did not yield revoke result");
            step(hold);
            d.p123_result_ready=1;
            until([&]{return revoke_results==1;},"host did not accept typed audit revoke result");
            d.p123_result_ready=0;
            step(4);
            need(revocations==1&&revoke_acks==1&&revoke_results==1&&revoke_holds>=hold,
                 "mounted exact selected qualification was not revoked and paid once");
"""
edits=[
 ('            d.p122_result_ready=0;\n            step(4);', '            d.p122_result_ready=0;\n'+PROBE+'            step(4);'),
 ('PASS dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile_failure_discard_abort_tombstone_snapshot_disposal_"<<label', 'PASS dxa_stock_failed_source_audit_revoke_"<<label'),
 ('    const Mode mode;', '    const Mode mode;\n    const bool late_probe;'),
 ('    explicit Bench(Mode m):mode(m),event(media_events(m)) {', '    explicit Bench(Mode m,bool probe):mode(m),late_probe(probe),event(media_events(m)) {'),
 ('        finish_group(j);verify_members(j);', '        finish_group(j);\n        if(late_probe)return;\n        verify_members(j);'),
 ('        fill_both();run_job(jobs[0]);', '        fill_both();run_job(jobs[0]);\n        if(late_probe)return;'),
 ('    Mode mode=Good;', '    Mode mode=Good;\n    bool late_probe=false;'),
 ('        if(flag=="--upper-b-read-media-error")mode=UpperMedia;', '        if(flag=="--p123-late-dcr"){mode=UpperMedia;late_probe=true;}\n        else if(flag=="--upper-b-read-media-error")mode=UpperMedia;'),
 ('try{Bench b(mode);b.run();return 0;}', 'try{Bench b(mode,late_probe);b.run();return 0;}'),
 ('    '+TB_OLD.replace('tb_','Vtb_',1)+' d;', '    '+TB_NEW.replace('tb_','Vtb_',1)+' d;'),
 ('#include "'+TB_OLD.replace('tb_','Vtb_',1)+'.h"', '#include "'+TB_NEW.replace('tb_','Vtb_',1)+'.h"'),
 ('    bool snapshot_result_held=false;', '    bool snapshot_result_held=false, revoke_held=false;\n    unsigned revocations=0,revoke_acks=0,revoke_results=0,revoke_holds=0,revoke_cycle=0;'),
 (base,base.replace('audit[1].qualified&&!upload[1].released','audit[1].qualified&&!upload[1].released&&!revocations')),
 ('    void tick() {',FUNCTION+'    void tick() {'),
 ('            const unsigned prior_abort_results=abort_results;', '            const unsigned prior_abort_results=abort_results, prior_snapshot_results=snapshot_results;'),
 ('            disposal_edges(j,prior_abort_results);','            disposal_edges(j,prior_abort_results);\n            revoke_edges(j,prior_snapshot_results);'),
 ('d.p122_result_ready=0;\n        d.', 'd.p122_result_ready=0;d.p123_result_ready=0;\n        d.'),
 ('&&bit(d.qualified_source,s)==(!bad_audit&&!released),','&&bit(d.qualified_source,s)==(!bad_audit&&!released&&!(late&&s==jobs[0].slot())),'),
 ('d.p122_disposed&&d.qualified_source==3','d.p122_disposed&&d.qualified_source==1&&d.p123_revoked_source==2'),
 ('            phase="B failure remains parked',held+'            phase="B failure remains parked'),
 ('                 <<" snapshot_dispose_held="<<snapshot_result_hold','                 <<" snapshot_dispose_held="<<snapshot_result_hold\n                 <<" audit_revoke_writes="<<revocations<<" audit_revoke_acks="<<revoke_acks\n                 <<" audit_revoke_results="<<revoke_results<<" audit_revoke_held="<<revoke_holds'),
]

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument('ancestor',type=Path)
    p.add_argument('out',type=Path)
    a=p.parse_args()
    for original,target,stamp,changes in [
        (TB_OLD+'.sv',TB_NEW+'.sv','14c0f75c252f83b2e8d14b373f9177196b586fd5f326e150f2fec51e480a8dd4',[
            ('module '+TB_OLD,'module '+TB_NEW),(OLD+' #(',NEW+' #('),
            ('    output wire p122_result_valid,',PUBLIC+'    output wire p122_result_valid,'),
            ('        .p122_result_valid,',''.join('        .'+n+',\n' for n in re.findall(r'(p123_[a-z_]+),',PUBLIC))+'        .p122_result_valid,'),
        ]),
        ('tb_stock_snapshot_disposal.cpp',CPP_NAME,'65af06c8f2a525755468a1e55d184404655e7a227f9342d78634e73698bb2415',edits),
    ]:
        body=make((a.ancestor/original).read_bytes(),stamp,changes)
        with (a.out/target).open('xb') as f:
            f.write(body)
        print(target,sha256(body).hexdigest(),len(changes),'inverse verified')

if __name__=='__main__':
    main()

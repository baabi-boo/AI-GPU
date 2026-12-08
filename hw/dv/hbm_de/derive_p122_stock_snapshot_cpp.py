#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Draft exact P122 remove-authority oracle over the real P121 stock mount."""
import argparse
from hashlib import sha256
from pathlib import Path

OLD='dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile_failure_discard_abort_tombstone'
NEW=OLD+'_snapshot_disposal'
SHA='caa60c5dd5ab5875a2170b4aa0d8d568fd408ec11955197ffc2744bb7cb28a96'
EDGE="""
    void disposal_edges(Job* job,unsigned previous_abort_results) {
        const bool activity=d.p122_media_error_paid||d.p122_dispose_taken||d.p122_disposed
                         ||d.p122_dispose_ack_fire||d.p122_result_valid;
        need(!d.p122_fault,"snapshot disposal owner diagnosed unexpected real stock transport");
        if (activity)
            need(job&&job->media_error()&&d.scope_live&&d.snapshot_scope_active
                 &&d.selected_group_epoch==job->epoch()&&d.selected_source_epoch==job->source_epoch()
                 &&d.selected_slot==job->slot()&&!d.scope_clear_fire&&!d.fill_release_fire
                 &&!d.loan_release_valid&&!d.group_retire_fire&&!d.route_joint_fire
                 &&!d.scope_reserve_fire&&!d.txbar_offer[0]&&!d.txbar_offer[1]
                 &&!d.stock_unlock[0]&&!d.stock_unlock[1],
                 "snapshot-authority transaction escaped exact media scope or spent original healthy release");
        if (d.p122_media_error_paid)
            need(!snapshot_error_paid&&d.snapshot_guard_pay_fire
                 &&d.p122_media_error_beat==(source_bases[job->slot()]+64)/64
                 &&d.snapshot_valid_mask==1&&!d.snapshot_media_error,
                 "new controller did not see the exact real originally paid upper READ error");
        if (d.p122_dispose_taken)
            need(snapshot_error_paid==1&&previous_abort_results==1&&!snapshot_disposed_writes
                 &&!d.p122_disposed&&!d.p122_dispose_ack_fire&&!d.p122_result_valid
                 &&d.snapshot_idle&&d.snapshot_media_error&&d.snapshot_valid_mask==1
                 &&!d.snapshot_demand_fire&&!d.snapshot_hit_fire&&!d.snapshot_fill_fire
                 &&!d.snapshot_guard_pay_fire&&!d.guard_req_valid,
                 "snapshot invalidation preceded genuine old abort pay or exact quiescent retained mask");
        if (d.p122_disposed)
            need(snapshot_disposed_writes==1&&d.snapshot_valid_mask==0
                 &&d.snapshot_media_error&&d.snapshot_idle&&!d.snapshot_demand_fire
                 &&!d.snapshot_hit_fire&&!d.snapshot_fill_fire&&!d.p122_dispose_taken,
                 "real post-disposal cached authority was not exactly zero or reopened");
        if (d.p122_dispose_ack_fire)
            need(snapshot_disposed_writes==1&&!snapshot_dispose_acks&&d.p122_disposed
                 &&!d.p122_result_valid,
                 "snapshot ACK did not follow a separate actual selected validity write");
        if (snapshot_result_held)
            need(d.p122_result_valid,"earned original snapshot disposal result was withdrawn");
        if (d.p122_result_valid)
            need(snapshot_dispose_acks==1&&!snapshot_results&&d.p122_disposed
                 &&d.p122_result_slot==job->slot()&&d.p122_result_source_epoch==job->source_epoch()
                 &&d.p122_result_group_epoch==job->epoch()&&d.p122_result_source_base==source_bases[job->slot()]
                 &&d.p122_result_source_end==source_bases[job->slot()]+128
                 &&d.p122_result_before_mask==1&&d.p122_result_after_mask==0&&d.p122_result_status==0,
                 "held snapshot result did not preserve exact old epoch/window and actual before/after masks");
        if (snapshot_results)
            need(!d.p122_result_valid&&!d.p122_dispose_ack_fire&&d.p122_disposed
                 &&!d.submit_ready&&!d.fill_arm_ready,
                 "accepted snapshot result released the old source or earned a second result");
        snapshot_error_paid+=unsigned(d.p122_media_error_paid);
        snapshot_disposed_writes+=unsigned(d.p122_dispose_taken);
        snapshot_dispose_acks+=unsigned(d.p122_dispose_ack_fire);
        snapshot_result_held=d.p122_result_valid&&!d.p122_result_ready;
        snapshot_result_hold+=unsigned(snapshot_result_held);
        snapshot_results+=unsigned(d.p122_result_valid&&d.p122_result_ready);
    }

"""
POST="""
            phase="hold selected failed snapshot invalidation without physical source release";
            until([&]{return d.p122_result_valid;},"real selected snapshot disposal did not yield typed receipt");
            step(hold);
            d.p122_result_ready=1;
            until([&]{return snapshot_results==1;},"host did not actually accept snapshot disposal receipt");
            d.p122_result_ready=0;
            step(4);
            need(snapshot_error_paid==1&&snapshot_disposed_writes==1&&snapshot_dispose_acks==1
                 &&snapshot_results==1&&snapshot_result_hold>=hold&&d.p122_disposed
                 &&d.snapshot_valid_mask==0&&d.snapshot_media_error&&d.lease_active&&d.scope_live,
                 "selected failed snapshot escaped the retained scope or was not genuinely invalidated");
"""

def project(raw):
    if sha256(raw).hexdigest()!=SHA:
        raise ValueError('exact P121 corrected native driver changed')
    text=raw.decode('utf-8')
    edits=[]
    def put(a,b):
        nonlocal text
        if text.count(a)!=1:
            raise ValueError('nonunique old native oracle anchor '+a)
        text=text.replace(a,b,1)
        edits.append((a,b))
    put(f'#include "Vtb_{OLD}_top.h"',f'#include "Vtb_{NEW}_top.h"')
    put(f'    Vtb_{OLD}_top d;',f'    Vtb_{NEW}_top d;')
    a='    bool abort_result_held=false;\n'
    put(a,a+'''    unsigned snapshot_error_paid=0,snapshot_disposed_writes=0,snapshot_dispose_acks=0;
    unsigned snapshot_results=0,snapshot_result_hold=0;
    bool snapshot_result_held=false;
''')
    put('d.snapshot_valid_mask==origin_mask()&&bool(d.snapshot_media_error)==snapshot_failed',
        'd.snapshot_valid_mask==(snapshot_disposed_writes?0u:origin_mask())&&bool(d.snapshot_media_error)==snapshot_failed')
    put('    void tick() {\n',EDGE+'    void tick() {\n')
    put('            abort_edges();\n','            const unsigned prior_abort_results=abort_results;\n            abort_edges();\n')
    a='            snapshot_scope_edge(j);\n'
    put(a,a+'            disposal_edges(j,prior_abort_results);\n')
    put('d.submit_slot=0;d.raw_ready=0;d.p120_result_allow=0;d.p121_result_ready=0;',
        'd.submit_slot=0;d.raw_ready=0;d.p120_result_allow=0;d.p121_result_ready=0;d.p122_result_ready=0;')
    a='            phase="B failure remains parked with A prepared and no accidental group/source recycle";'
    put(a,POST+a)
    put('&&d.snapshot_media_error&&d.snapshot_valid_mask==1&&d.qualified_source==3',
        '&&d.snapshot_media_error&&d.snapshot_valid_mask==0&&d.p122_disposed&&d.qualified_source==3')
    a=f'        std::cout<<"PASS {OLD}_"<<label'
    put(a,f'        std::cout<<"PASS {NEW}_"<<label'
        '\n                 <<" snapshot_error_paid="<<snapshot_error_paid<<" snapshot_dispose="<<snapshot_disposed_writes'
        '\n                 <<" snapshot_dispose_ack="<<snapshot_dispose_acks<<" snapshot_dispose_results="<<snapshot_results'
        '\n                 <<" snapshot_dispose_held="<<snapshot_result_hold')
    inverse=text
    for a,b in reversed(edits):
        if inverse.count(b)!=1:
            raise ValueError('nonunique exact C++ inverse')
        inverse=inverse.replace(b,a,1)
    if inverse.encode('utf-8')!=raw:
        raise ValueError('C++ inverse failure')
    return text.encode('utf-8')

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('out',type=Path)
    a=p.parse_args()
    body=project(a.source.read_bytes())
    with a.out.open('xb') as f:
        f.write(body)
    print(sha256(body).hexdigest())

if __name__=='__main__':
    main()

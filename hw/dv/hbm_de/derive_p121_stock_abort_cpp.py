#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Draft mounted P121 native oracle on exact P120 pay/hold scoreboard."""
import argparse
from hashlib import sha256
from pathlib import Path

OLD = 'dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile_failure_discard'
NEW = OLD + '_abort_tombstone'
SHA = 'e711dff02bc51899ef14a1cf5c19f570b2c4b0091723096d69935b502ec7191d'
EDGE = """
    void abort_edges() {
        const bool activity=d.p121_group_book||d.p121_abort_commit||d.p121_abort_quiesced
                 ||d.p121_abort_ack_fire||d.p121_result_valid||d.p121_discard_result_fire;
        need(!d.p121_fault,"typed abort execution owner faulted on the mounted stock path");
        if (activity)
            need(active&&active->media_error()&&active->raw==1&&
                 d.lease_active&&d.scope_live&&d.snapshot_scope_active&&d.snapshot_idle
                 &&d.snapshot_media_error&&!d.snapshot_protocol_fault
                 &&d.loan_adapter_active&&d.loan_adapter_quarantined
                 &&d.selected_group_epoch==active->epoch()&&d.selected_source_epoch==active->source_epoch()
                 &&d.group_quarantined&&d.tile_sealed==3&&d.member_lease[0]&&d.member_lease[1]
                 &&!d.group_retire_fire&&!d.loan_release_valid&&!d.fill_release_fire&&!d.scope_clear_fire
                 &&!d.txbar_offer[0]&&!d.txbar_offer[1]&&!d.stock_unlock[0]&&!d.stock_unlock[1]
                 &&!d.dxa_req_valid[0]&&!d.dxa_req_valid[1]&&!d.guard_req_valid,
                 "abort escaped exact paid failure, real drained execution, or fenced selected source");
        if (d.p121_group_book)
            need(!abort_books&&cancel[0].tickets+cancel[1].tickets>0
                 &&!d.p121_abort_commit&&!d.p121_result_valid,
                 "abort admission was not a later exact paid original ticket");
        for (unsigned r=0;r<2;++r) {
            if (bit(d.p121_discard_result_fire,r))
                need(abort_books==1&&bit(d.p120_result_valid,r)
                     &&bit(d.p120_result_allow,r)&&cancel[r].acks==1&&!cancel[r].results,
                     "new retire credit did not take the true original distinct P120 receipt");
        }
        if (d.p121_abort_commit)
            need(abort_books==1&&!abort_commits&&cancel[0].results==1&&cancel[1].results==1
                 &&!d.p121_abort_quiesced&&!d.p121_abort_ack_fire&&!d.p121_result_valid,
                 "abort apply did not follow both distinct prior P120 payments on one common edge");
        if (d.p121_abort_quiesced)
            need(abort_commits==1&&d.p121_abort_quiesced==3
                 &&!d.p121_abort_commit&&!d.p120_state_fire&&!d.p120_actual_write,
                 "actual simultaneous endpoint tombstones were missing, split or repeated");
        if (d.p121_abort_ack_fire)
            need(abort_commits==1&&!abort_acks&&d.p121_abort_quiesced==3&&!d.p121_result_valid,
                 "new terminal did not follow separate real registered two-endpoint state effect");
        if (abort_result_held)
            need(d.p121_result_valid,"earned exact abort result was retracted under backpressure");
        if (d.p121_result_valid) {
            need(abort_acks==1&&!abort_results&&d.p121_abort_quiesced==3
                 &&d.p121_result_group_epoch==active->epoch()&&d.p121_result_seq==seq_pair(active->index)
                 &&field(d.p121_result_slot,5,0)==3&&field(d.p121_result_slot,5,1)==5
                 &&d.p121_result_phase==unsigned(active->index?3u:0u)&&d.p121_result_status==0
                 &&field(d.p121_result_bytes,32,0)==active->member[0].count(0)
                 &&field(d.p121_result_bytes,32,1)==active->member[1].count(0),
                 "abort receipt did not preserve exact retained failure tuple");
        }
        if (abort_results)
            need(!d.p121_result_valid&&d.p121_abort_quiesced==3&&!d.submit_ready,
                 "old successful execution tombstone reopened later source or old report");
        abort_books+=unsigned(d.p121_group_book);
        abort_commits+=unsigned(d.p121_abort_commit);
        abort_acks+=unsigned(d.p121_abort_ack_fire);
        abort_result_held=d.p121_result_valid&&!d.p121_result_ready;
        abort_hold_cycles+=unsigned(abort_result_held);
        abort_results+=unsigned(d.p121_result_valid&&d.p121_result_ready);
    }

"""
POST = """
            phase="hold exact retired-execution result while source remains fenced";
            until([&]{return d.p121_result_valid;},"real two-endpoint commit did not yield typed abort result");
            step(hold);
            d.p121_result_ready=1;
            until([&]{return abort_results==1;},"host did not pay exact retained execution abort result");
            d.p121_result_ready=0;
            step(4);
            need(abort_books==1&&abort_commits==1&&abort_acks==1&&abort_results==1
                 &&abort_hold_cycles>=hold&&d.p121_abort_quiesced==3&&d.lease_active&&d.scope_live,
                 "typed common abort did not finish while preserving old selected source and lease fence");
"""

def project(body):
    if sha256(body).hexdigest()!=SHA:
        raise ValueError('original proved P120 native oracle changed')
    text=body.decode('utf-8')
    edits=[]
    def put(old,new):
        nonlocal text
        if text.count(old)!=1:
            raise ValueError('nonunique previous fixture anchor '+old)
        text=text.replace(old,new,1)
        edits.append((old,new))
    put(f'#include "Vtb_{OLD}_top.h"',f'#include "Vtb_{NEW}_top.h"')
    put(f'    Vtb_{OLD}_top d;',f'    Vtb_{NEW}_top d;')
    a='    std::array<Cancel,2> cancel{};\n'
    put(a,a+'''    unsigned abort_books=0, abort_commits=0, abort_acks=0, abort_results=0, abort_hold_cycles=0;
    bool abort_result_held=false;
''')
    put('    void tick() {\n',EDGE+'    void tick() {\n')
    put('            discarded_edges();\n','            abort_edges();\n            discarded_edges();\n')
    a='            next.results+=valid&&!next.held;\n'
    put(a,'''            const bool actual_take=bit(d.p121_discard_result_fire,r);
            need(actual_take==bool(valid&&!next.held),
                 "observed stock P120 result READY was not the actual transfer");
            next.results+=actual_take;
''')
    put('d.submit_slot=0;d.raw_ready=0;d.p120_result_ready=0;',
        'd.submit_slot=0;d.raw_ready=0;d.p120_result_ready=0;d.p121_result_ready=0;')
    a='            phase="B failure remains parked with A prepared and no accidental group/source recycle";'
    put(a,POST+a)
    before=f'        std::cout<<"PASS {OLD}_"<<label'
    put(before,f'        std::cout<<"PASS {NEW}_"<<label'
        '\n                 <<" abort_books="<<abort_books<<" abort_commits="<<abort_commits'
        '\n                 <<" abort_acks="<<abort_acks<<" abort_results="<<abort_results'
        '\n                 <<" abort_held="<<abort_hold_cycles')
    if text.count('d.p120_result_ready') != 6:
        raise ValueError('changed exact stock discard hold-control positions')
    text=text.replace('d.p120_result_ready','d.p120_result_allow')
    inverse=text.replace('d.p120_result_allow','d.p120_result_ready')
    inverse=inverse.replace('bit(d.p120_result_ready,r)&&cancel[r].acks==1',
                            'bit(d.p120_result_allow,r)&&cancel[r].acks==1')
    for old,new in reversed(edits):
        if inverse.count(new)!=1:
            raise ValueError('nonunique actual C++ inverse')
        inverse=inverse.replace(new,old,1)
    if inverse.encode('utf-8')!=body:
        raise ValueError('P120 C++ inverse failed')
    return text.encode('utf-8')

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('out',type=Path)
    args=p.parse_args()
    result=project(args.source.read_bytes())
    with args.out.open('xb') as f:
        f.write(result)
    print(sha256(result).hexdigest())

if __name__=='__main__':
    main()

#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind the prior immutable mounted oracle to the optional discard surface."""
import argparse
from hashlib import sha256
from pathlib import Path

OLD = 'dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile'
NEW = OLD + '_failure_discard'
PIN = 'db20a01c9a46f281e5475fc9b6ed550c643c294d6a1e80cbe1f6002ed61734d5'
SAMPLER = """
    void discarded_edges() {
        need(!d.p120_provenance_fault && !d.p120_owner_fault && !d.p120_parked,
             "authentic stock failure provenance or typed discard unexpectedly parked");
        for (unsigned r=0; r<2; ++r) {
            const auto &c=cancel[r];
            const bool valid=bit(d.p120_result_valid,r);
            const bool authorized=active && active->media_error() && active->raw==1
                && active->member[r].member_done==1 && active->member[r].owner_drains==1
                && bit(d.tile_sealed,r) && d.member_lease[r];
            const bool ticket=bit(d.p120_ticket_fire,r), probe=bit(d.p120_probe_fire,r);
            const bool state=bit(d.p120_state_fire,r), ack=bit(d.p120_ack_fire,r);
            constexpr unsigned physical_slot_bits=5; // frozen four-warp, eight-barrier stock profile
            need(!(ticket||probe||state||ack||valid)||authorized,
                 "discard activity preceded real paid public failure and exact member/owner seal");
            need(bit(d.p120_actual_write,r)==bool(d.stock_store_valid[r]||state)
                 && !(d.stock_store_valid[r]&&state),
                 "real barrier RAM state write was unclassified or credited twice");
            if (authorized) {
                need(!d.txbar_offer[r]&&!d.txbar_fire[r]&&!d.stock_unlock[r]
                     &&!d.group_retire_fire&&!d.loan_release_valid&&!d.fill_release_fire&&!d.scope_clear_fire,
                     "local failure discard woke a warp or escaped into normal retirement");
            }
            if (ticket) need(!c.tickets&&!probe&&!state&&!ack&&!valid,
                             "ticket did not precede one separate lower probe");
            if (probe) need(c.tickets==1&&!c.probes&&!state&&!ack&&!valid
                            && !bit(d.p120_actual_write,r),
                            "paid ticket did not own a separate real idle SRAM probe");
            if (state)
                need(c.probes==1&&!c.writes&&!ack&&!valid
                     && field(d.p120_actual_write_slot,physical_slot_bits,r)==slot+2*r
                     && bit(d.p120_actual_valid,r) && field(d.p120_actual_events,16,r)==1
                     && bit(d.p120_actual_waiters_empty,r) && bit(d.p120_actual_zero,r)
                     && !bit(d.p120_actual_phase_write,r)
                     && bit(d.p120_actual_phase,r)==bool(active->index)
                     && bit(d.p120_actual_phase_next,r)==bool(active->index),
                     "paid barrier clear did not use actual reserved RAM slot, phase and one event");
            if (ack) need(c.writes==1&&!c.acks&&!valid&&!state&&!probe,
                          "held lower ACK did not follow one genuine prior RAM mutation");
            if (c.held) need(valid,"held discard result disappeared before the real result take");
            if (valid)
                need(c.acks==1&&!c.results&&field(d.p120_result_group_epoch,32,r)==active->epoch()
                     && field(d.p120_result_role,2,r)==2*r
                     && field(d.p120_result_member_seq,32,r)==active->member[r].seq()
                     && field(d.p120_result_bar_slot,physical_slot_bits,r)==slot+2*r
                     && bit(d.p120_result_bar_phase,r)==bool(active->index)
                     && field(d.p120_result_member_bytes,32,r)==active->member[r].count(0)
                     && field(d.p120_result_status,2,r)==0,
                     "native discard receipt was wrong identity, prefix, phase or status");
            auto &next=cancel[r];
            next.tickets+=ticket;next.probes+=probe;next.writes+=state;next.acks+=ack;
            next.held=valid&&!bit(d.p120_result_ready,r);
            next.hold_cycles+=next.held;
            next.results+=valid&&!next.held;
        }
    }

"""
FINISH = """
            phase="hold independent typed local discard receipts after paid stock failure";
            until([&]{return d.p120_result_valid==3;},
                  "both prior sealed stock roles did not yield genuine local discard");
            step(hold);
            d.p120_result_ready=1;
            until([&]{return cancel[0].results==1;},"selected role0 discard result did not take");
            d.p120_result_ready=0;
            step(hold);
            need(d.p120_result_valid==2&&cancel[1].results==0&&cancel[1].hold_cycles>=2*hold,
                 "peer discard receipt was not independently held after role0 paid");
            d.p120_result_ready=2;
            until([&]{return cancel[1].results==1;},"selected role2 discard result did not take");
            d.p120_result_ready=0;
            step(4);
            for (const auto &c:cancel)
                need(c.tickets==1&&c.probes==1&&c.writes==1&&c.acks==1&&c.results==1
                     && c.hold_cycles>=hold,"failure lacked one real per-role RAM discard sequence");
"""
def project(raw: bytes) -> bytes:
    if sha256(raw).hexdigest() != PIN:
        raise ValueError('frozen mounted C++ changed')
    text, edits = raw.decode('utf-8'), []
    def put(old, new):
        nonlocal text
        if text.count(old) != 1:
            raise ValueError(f'nonunique stock driver context: {old}')
        text = text.replace(old, new, 1)
        edits.append((old, new))
    put(f'#include "Vtb_{OLD}_top.h"', f'#include "Vtb_{NEW}_top.h"')
    put(f'    Vtb_{OLD}_top d;', f'    Vtb_{NEW}_top d;')
    counts = '    unsigned format_count=0,old_cold_w=0,contender_hold=0;\n'
    put(counts, counts + """    struct Cancel {
        unsigned tickets=0, probes=0, writes=0, acks=0, results=0, hold_cycles=0;
        bool held=false;
    };
    std::array<Cancel,2> cancel{};
""")
    put('    void tick() {\n', SAMPLER + '    void tick() {\n')
    put('        if(!d.reset) {\n            need(!d.protocol_fault',
        '        if(!d.reset) {\n            discarded_edges();\n            need(!d.protocol_fault')
    init = '        d.submit_slot=0;d.raw_ready=0;'
    put(init, init + 'd.p120_result_ready=0;')
    finish = '            phase="B failure remains parked with A prepared and no accidental group/source recycle";'
    put(finish, FINISH + finish)
    report = f'        std::cout<<"PASS {OLD}_"<<label'
    put(report, f'        std::cout<<"PASS {NEW}_"<<label'
        '\n                 <<" cancel0="<<cancel[0].results<<" cancel2="<<cancel[1].results'
        '\n                 <<" cancel_w0="<<cancel[0].writes<<" cancel_w2="<<cancel[1].writes'
        '\n                 <<" cancel_hold0="<<cancel[0].hold_cycles<<" cancel_hold2="<<cancel[1].hold_cycles')
    inverse = text
    for old, new in reversed(edits):
        if inverse.count(new) != 1:
            raise ValueError('ambiguous driver inverse')
        inverse = inverse.replace(new, old, 1)
    if inverse.encode('utf-8') != raw:
        raise ValueError('driver inverse mismatch')
    return text.encode('utf-8')

def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument('src', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    blob = project(args.src.read_bytes())
    with args.output.open('xb') as stream:
        stream.write(blob)
    print(sha256(blob).hexdigest())

if __name__ == '__main__':
    main()

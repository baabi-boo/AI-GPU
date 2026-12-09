#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Select public raw stage observation on the exact mounted warm queue."""
import argparse
from hashlib import sha256
from pathlib import Path

ROLES={
    "bank":"12b3f69a9d1051e4954af2e46e5cea59ba17855dafd080644d33a7efe76f8627",
    "board":"863cd490fc3e6eeee49903b0ea62c09f19b7f64e119a3fcfb5941c3ebc9c9476",
    "driver":"97def9e81fc578dbd6b1eb2f11c769e222beb1bce4977c1acda5dcc017bef245",
}

def apply(text,pairs):
    for old,new in pairs:
        if text.count(old)!=1: raise ValueError(f"unknown exact stage role {old!r}")
        changed=text.replace(old,new,1)
        if changed.count(new)!=1 or changed.replace(new,old,1)!=text:
            raise ValueError("non-reversible stage observation projection")
        text=changed
    return text

def bank(text):
    return apply(text,(
        ("    parameter bit WIDE_LMEM_WINDOW = 1'b0\n) (",
         "    parameter bit WIDE_LMEM_WINDOW = 1'b0,\n    parameter bit EXPORT_STAGE_OBSERVATION = 1'b0\n) ("),
        ("    output wire protocol_fault\n);",
         """    output wire protocol_fault,
    output wire stage_obs_valid,
    output wire stage_obs_ready,
    output wire [63:0] stage_obs_ticket,
    output wire [31:0] stage_obs_epoch,
    output wire [7:0] stage_obs_tag
);"""),
        ("        .WIDE_LMEM_WINDOW(WIDE_LMEM_WINDOW)\n    ) host (",
         "        .WIDE_LMEM_WINDOW(WIDE_LMEM_WINDOW), .EXPORT_STAGE_OBSERVATION(EXPORT_STAGE_OBSERVATION)\n    ) host ("),
        ("        .protocol_fault\n    );\nendmodule",
         "        .protocol_fault, .stage_obs_valid, .stage_obs_ready, .stage_obs_ticket, .stage_obs_epoch, .stage_obs_tag\n    );\nendmodule"),
    ))

def board(text):
    return apply(text,(
        ("    output wire ingress_staged_fire,",
         """    output wire p203_stage_obs_valid, p203_stage_obs_ready,
    output wire [63:0] p203_stage_obs_ticket,
    output wire [31:0] p203_stage_obs_epoch,
    output wire [7:0] p203_stage_obs_tag,
    output wire ingress_staged_fire,"""),
        ('''    assign ingress_staged_fire = u_banked.host.stage_in_valid && u_banked.host.stage_in_ready;
    assign ingress_staged_ticket = u_banked.host.stage_in_ticket;
    assign ingress_staged_epoch = u_banked.host.stage_in_epoch;''',
         '''    wire p203_stage_valid_from_queue;
    assign p203_stage_obs_valid = p203_stage_valid_from_queue;
    assign ingress_staged_fire = p203_stage_obs_valid && p203_stage_obs_ready;
    assign ingress_staged_ticket = p203_stage_obs_ticket;
    assign ingress_staged_epoch = p203_stage_obs_epoch;'''),
        ("    VX_dxa_v2_b2_banked_descriptor_queue #(.DE_HISTORY_BYTES(512), .HOST_ID(6'h19)) u_banked (",
         """    VX_dxa_v2_b2_banked_descriptor_queue #(
        .DE_HISTORY_BYTES(512), .HOST_ID(6'h19), .EXPORT_STAGE_OBSERVATION(1'b1)
    ) u_banked ("""),
        ("        .busy(queue_busy), .parked(queue_parked), .protocol_fault(queue_protocol),",
         """        .busy(queue_busy), .parked(queue_parked), .protocol_fault(queue_protocol),
        .stage_obs_valid(p203_stage_valid_from_queue), .stage_obs_ready(p203_stage_obs_ready),
        .stage_obs_ticket(p203_stage_obs_ticket), .stage_obs_epoch(p203_stage_obs_epoch), .stage_obs_tag(p203_stage_obs_tag),"""),
        ("        && !u_banked.host.stage_in_valid && !u_banked.host.queue.dispatch_valid && !raw_host_valid",
         "        && !p203_stage_obs_valid && !u_banked.host.queue.dispatch_valid && !raw_host_valid"),
        ('''        .stage_valid(u_banked.host.stage_in_valid), .stage_ready(u_banked.host.stage_in_ready),
        .stage_ticket(u_banked.host.stage_in_ticket), .stage_epoch(u_banked.host.stage_in_epoch),
        .stage_tag(u_banked.host.incoming.tag),''',
         '''        .stage_valid(p203_stage_obs_valid), .stage_ready(p203_stage_obs_ready),
        .stage_ticket(p203_stage_obs_ticket), .stage_epoch(p203_stage_obs_epoch),
        .stage_tag(p203_stage_obs_tag),'''),
    ))

def driver(text):
    return apply(text,(
        ("    bool prospective_writer_probe=false, witness_veto=false;",
         "    bool prospective_writer_probe=false, witness_veto=false, stage_hold_probe=false;\n"
         "    unsigned stage_hold_samples=0, observed_resumed_stage=0;"),
        ('''            if(m=="checked-witness-veto") witness_veto=true;
            if(m=="fifth-post-ok"||m=="fifth-post-host-error"||m=="post-debt-route-probe"||m=="checked-witness-veto") {''',
         '''            if(m=="checked-witness-veto") witness_veto=true;
            if(m=="stage-observation-hold") stage_hold_probe=true;
            if(m=="fifth-post-ok"||m=="fifth-post-host-error"||m=="post-debt-route-probe"||
               m=="checked-witness-veto"||m=="stage-observation-hold") {'''),
        ('''        } else {
            wait([&] { return d.ingress_report_valid; }, "exact typed ingress terminal unavailable");''',
         '''        } else {
            if(stage_hold_probe&&fifth_scope&&j.slot_b()) {
                const auto before_stage=stage_goods;
                wait([&] {return job_r==2;},"stage observation needs both actual metadata responses");
                check(stage_goods==before_stage&&!d.ingress_report_valid,
                      "stage test did not catch real checked descriptor before stage pay");
                d.stop_new=1;
                hold(hold_edges);
                check(d.p203_stage_obs_valid&&!d.p203_stage_obs_ready&&
                      d.p203_stage_obs_ticket==j.ticket()&&d.p203_stage_obs_epoch==j.epoch()&&
                      d.p203_stage_obs_tag==j.tag&&stage_goods==before_stage&&!(d.ledger_stage_seen&2u),
                      "public raw stage observation lost genuine held VALID or immutable identity when READY was low");
                for(unsigned i=0;i<8;++i) {
                    hold(1);
                    check(d.p203_stage_obs_valid&&!d.p203_stage_obs_ready&&d.p203_stage_obs_ticket==j.ticket()&&
                          d.p203_stage_obs_epoch==j.epoch()&&d.p203_stage_obs_tag==j.tag&&stage_goods==before_stage&&
                          !(d.ledger_stage_seen&2u)&&!d.ingress_report_valid,
                          "raw stage hold rewrote data or credited an unaccepted descriptor");
                    ++stage_hold_samples;
                }
                d.stop_new=0; d.clk=0;d.eval();
                check(d.p203_stage_obs_valid&&d.p203_stage_obs_ready&&d.p203_stage_obs_ticket==j.ticket(),
                      "resumed ready was not an actual same held descriptor handshake");
                wait([&] {return stage_goods==before_stage+1;},"resumed raw offer did not pay exactly once");
                check((d.ledger_stage_seen&2u)&&stage_goods==before_stage+1,"ledger missed real observed stage");
                ++observed_resumed_stage;
            }
            wait([&] { return d.ingress_report_valid; }, "exact typed ingress terminal unavailable");'''),
        ('''                     <<" staged="<<d.staged_tail<<" qualified="<<d.qualified_tail<<" post_books="<<fifth_post_books<<'\\n';
        d.final();''',
         '''                     <<" staged="<<d.staged_tail<<" qualified="<<d.qualified_tail<<" post_books="<<fifth_post_books<<'\\n';
        if(stage_hold_probe)
            std::cout<<"P203_STAGE_OBSERVATION_PASS held_samples="<<stage_hold_samples
                     <<" resumed_stage="<<observed_resumed_stage<<" original_retires="<<fifth_host_retires<<'\\n';
        d.final();'''),
    ))

def main():
    parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    parser.add_argument("--role",required=True,choices=ROLES)
    parser.add_argument("--source",required=True,type=Path)
    parser.add_argument("--out",required=True,type=Path)
    args=parser.parse_args()
    raw=args.source.read_bytes()
    if sha256(raw).hexdigest()!=ROLES[args.role]:
        raise ValueError(f"unknown measured stage role: {args.role}")
    selected={"bank":bank,"board":board,"driver":driver}[args.role](raw.decode())
    with args.out.open("xb") as out:
        out.write(selected.encode())

if __name__=="__main__":
    main()

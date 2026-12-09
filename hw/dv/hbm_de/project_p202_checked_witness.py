#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind the public checked pair and checked host membership to real routes."""
import argparse
from hashlib import sha256
from pathlib import Path

INPUTS={
    "board":"4bfa71a26469a2eaad0b74dbaa7eda1191d3ce23ce917a9fd2eedbf438aeb814",
    "driver":"60c66a11e31273bdc4c9611ffd1d0cad0af0f3636d049fca92df66dfa45a367e",
    "unit":"775c56379c9b944daa99d66079f9b723bf1eaa99c04e97035af35e7fe9e9ca77",
}

def once(text,before,after):
    if text.count(before)!=1:
        raise ValueError(f"missing or repeated exact witness role {before!r}")
    result=text.replace(before,after,1)
    if result.count(after)!=1 or result.replace(after,before,1)!=text:
        raise ValueError("witness insertion cannot exactly recover preimage")
    return result

def board(text):
    changes=(
        ("    input wire p201_prospective_warm_route,",
         "    input wire p201_prospective_warm_route,\n"
         "    input wire p202_omit_fifth_ingest_pay,\n"
         "    output wire p202_omitted_ingest_pay, p202_pair_intake_checked, p202_host_checked_member,"),
        ('''    wire fourth_origin_a = (host_ticket === fourth_granted_first) &&
        (host_epoch === stock_generation_ledger.job_q[0].epoch) &&
        (rsp_tag === stock_generation_ledger.job_q[0].tag);
    wire fourth_origin_b = (host_ticket === fourth_granted_last) &&
        (host_epoch === stock_generation_ledger.job_q[1].epoch) &&
        (rsp_tag === stock_generation_ledger.job_q[1].tag);
    wire fourth_original_allow = fourth_route && fourth_post_host_allowed &&
        (fourth_granted_epoch === alloc_current_epoch) && (fourth_origin_a || fourth_origin_b);''',
         '''    wire fourth_granted_ticket = (host_ticket === fourth_granted_first) || (host_ticket === fourth_granted_last);
    wire fourth_locked_ledger = (ledger_booked === 1'b1) &&
        (ledger_booked_epoch === fourth_granted_epoch) && (ledger_booked_base === fourth_granted_base) &&
        (ledger_first_ticket === fourth_granted_first) && (ledger_last_ticket === fourth_granted_last);
    wire fourth_original_allow = fourth_route && fourth_post_host_allowed &&
        (fourth_granted_epoch === alloc_current_epoch) && fourth_locked_ledger &&
        fourth_granted_ticket && p202_host_checked_member;'''),
        ('''    wire actual_pair_checked = fourth_owned_scope && (ledger_ingress_seen === 2'b11) &&
        (ledger_stage_seen === 2'b11) && (ledger_ingest_paid === 2'b11) &&
        (stock_generation_ledger.ingest_good_q === 2'b11) && (ledger_metadata_paid === 4'b1010)
        && !ingress_report_valid && !src_axi_arvalid && !src_axi_rvalid && !u_banked.host.stage_in_valid;''',
         '''    wire checked_scope_witness = p202_pair_intake_checked;
    wire actual_pair_checked = fourth_owned_scope && (ledger_booked === 1'b1) &&
        (ledger_booked_epoch === alloc_current_epoch) && (ledger_booked_base === alloc_current_base) &&
        (ledger_first_ticket === alloc_current_first) && (ledger_last_ticket === alloc_current_last) &&
        checked_scope_witness;'''),
        ("    VX_dxa_v2_b2_generation_drain_ledger stock_generation_ledger (",
         '''    // Only the test may omit the real fifth-second *paid observation*;
    // the actual stock stage/result remains unmodified, including held raw VALID.
    assign p202_omitted_ingest_pay = p202_omit_fifth_ingest_pay &&
        (ingress_report_valid === 1'b1) && (ingress_ready_to_report === 1'b1) &&
        (ingress_report_ticket === 64'd640);
    VX_dxa_v2_b2_generation_drain_ledger stock_generation_ledger ('''),
        ("        .metadata_paid(ledger_metadata_paid)\n    );\n    assign actual_dispatch_ticket",
         "        .metadata_paid(ledger_metadata_paid), .pair_intake_checked(p202_pair_intake_checked),\n"
         "        .host_checked_member(p202_host_checked_member)\n    );\n    assign actual_dispatch_ticket"),
    )
    for before,after in changes:
        text=once(text,before,after)
    start=text.index("    VX_dxa_v2_b2_generation_drain_ledger stock_generation_ledger (")
    end=text.index("    assign actual_dispatch_ticket",start)
    masked=once(text[start:end],
        "        .ingest_rsp_valid(ingress_report_valid), .ingest_rsp_ready(ingress_ready_to_report),",
        "        .ingest_rsp_valid(ingress_report_valid && !p202_omitted_ingest_pay), .ingest_rsp_ready(ingress_ready_to_report),")
    return text[:start]+masked+text[end:]

def driver(text):
    changes=(
        ("    bool prospective_writer_probe=false;",
         "    bool prospective_writer_probe=false, witness_veto=false;\n    unsigned omitted_ingest=0;"),
        ('''            if(m=="post-debt-route-probe") prospective_writer_probe=true;
            if(m=="fifth-post-ok"||m=="fifth-post-host-error"||m=="post-debt-route-probe") {''',
         '''            if(m=="post-debt-route-probe") prospective_writer_probe=true;
            if(m=="checked-witness-veto") witness_veto=true;
            if(m=="fifth-post-ok"||m=="fifth-post-host-error"||m=="post-debt-route-probe"||m=="checked-witness-veto") {'''),
        ("        d.p201_prospective_warm_route=0;\n        d.seed_valid=0;",
         "        d.p201_prospective_warm_route=0;\n        d.p202_omit_fifth_ingest_pay=0;\n        d.seed_valid=0;"),
        ('''                if(fifth_scope) {
                    check(fifth_active&&d.alloc_current_epoch==fifth_epoch&&''',
         '''                if(d.p202_omitted_ingest_pay) {
                    check(witness_veto&&fifth_scope&&d.ingress_report_ticket==640&&
                          d.ingress_report_stage_paid&&d.ingress_report_status==0,
                          "the omitted witness was not a genuine second successful stock paid ingest");
                    ++omitted_ingest;
                }
                if(fifth_scope) {
                    check(fifth_active&&d.alloc_current_epoch==fifth_epoch&&'''),
        ("            d.ingress_ready_to_report=1;\n            wait([&] { return ingest_responses==reports+1; },",
         "            if(witness_veto&&fifth_scope&&j.slot_b()&&status==0) d.p202_omit_fifth_ingest_pay=1;\n"
         "            d.ingress_ready_to_report=1;\n            wait([&] { return ingest_responses==reports+1; },"),
        ("        if(fifth_post_requested) dispatch_fifth(next);",
         '''        if(witness_veto) {
            check(omitted_ingest==1&&fifth_checked==2&&fifth_stage==2&&d.ledger_stage_seen==3&&
                  d.ledger_ingest_paid==1&&!d.p202_pair_intake_checked&&d.staged_tail==640&&
                  d.qualified_tail==512&&d.slot_live==3&&!d.ingress_report_valid,
                  "witness-loss control did not retain stock's real stage and exactly one missing paid witness");
            const auto candidate=fifth_actor.pending_post();
            check(candidate&&candidate->last==640&&candidate->page_epoch==fifth_epoch,
                  "ordinary client did not actually see both original paid ingest reports");
            d.fourth_post_page_epoch=candidate->page_epoch;d.fourth_post_expected_end=candidate->last;
            d.fourth_post_valid=1;d.clk=0;d.eval();
            check(!d.fourth_post_ready&&!fifth_post_books&&!fifth_aw&&!fifth_w,
                  "both paid stock stages must not substitute for missing second ledger witness on true POST READY");
            hold(hold_edges);d.fourth_post_valid=0;
            check(!d.fourth_post_ready&&!fifth_post_books&&!fifth_aw&&!fifth_w&&!fifth_b&&!d.fourth_post_host_allowed&&
                  d.fourth_actual_stock_tail==512&&d.qualified_tail==512&&d.retired_tail==512&&
                  d.staged_tail==640&&d.slot_live==3&&total.launches==8&&cmp_b==16,
                  "witness loss moved a live stock grant, AW/W/B or retirement");
        } else if(fifth_post_requested) dispatch_fifth(next);'''),
        ('''            std::cout<<"P201_WRITER_DEBT_ROUTE_PASS scoped_b="<<fifth_b<<" original_retires="<<fifth_host_retires<<'\\n';
        d.final();''',
         '''            std::cout<<"P201_WRITER_DEBT_ROUTE_PASS scoped_b="<<fifth_b<<" original_retires="<<fifth_host_retires<<'\\n';
        if(witness_veto)
            std::cout<<"P202_CHECKED_WITNESS_VETO_PASS omitted_ingest="<<omitted_ingest
                     <<" actual_paid_ingest="<<fifth_checked<<" ledger_paid_mask="<<unsigned(d.ledger_ingest_paid)
                     <<" staged="<<d.staged_tail<<" qualified="<<d.qualified_tail<<" post_books="<<fifth_post_books<<'\\n';
        d.final();'''),
    )
    for before,after in changes:
        text=once(text,before,after)
    return text

def unit(text):
    text=once(text,"module tb_p189_generation_drain_ledger;","module tb_p202_checked_ledger_witness;")
    text=once(text,"    wire terminal_failed;",
        "    wire terminal_failed;\n    wire pair_intake_checked, host_checked_member;")
    return once(text,
        '        $display("P189_GENERATION_DRAIN_LEDGER_PASS checks=%0d cases=%0d", checks, cases);',
        """        new_case("actual successful paid pair versus held report and known quiet");
        arm(32'd0,32'd1,64'd0);
        check(!pair_intake_checked&&!host_checked_member,"empty new scope cannot mint pair or member");
        prepare_slot(0);
        drive_host(0); #1;
        check(host_checked_member&&!pair_intake_checked,"paid exact first job does not witness full pair");
        host_valid=0;
        take_ingress(1);
        read_owned(1,0);read_owned(1,1);take_stage(1);
        drive_ingest_report(1); #1;
        check(!pair_intake_checked&&ingest_paid===2'b01&&stage_seen===2'b11,
              "both real stages and held second ingest are not checked pair");
        tick();ingest_rsp_ready=1;tick();
        #1; check(!pair_intake_checked&&ingest_paid===2'b11,"paid report still visibly held at raw pin");
        {ingest_rsp_valid,ingest_rsp_ready}='0;
        #1;check(pair_intake_checked&&!drained_now&&!sealed_valid,"paired paid witness is pre-POST, not retire seal");
        meta_ar_valid=1; #1;check(!pair_intake_checked,"raw AR valid inhibits quiet without payment"); meta_ar_valid=0;
        meta_r_valid=1; #1;check(!pair_intake_checked,"raw R valid inhibits quiet without payment"); meta_r_valid=0;
        stage_valid=1; #1;check(!pair_intake_checked,"raw stage valid inhibits quiet without payment"); stage_valid=0;
        #1;check(pair_intake_checked,"quiet restored without new booking");
        drive_host(1); #1;
        check(host_checked_member&&!host_ready&&host_paid===2'b00,"held exact checked member is not host PAYMENT");
        host_epoch=job_epoch(0); #1;check(!host_checked_member,"same shared tag cannot hide foreign job epoch");
        host_epoch=job_epoch(1);host_tag=SHARED_TAG+8'd1; #1;check(!host_checked_member,"foreign tag cannot match slot identity");
        host_tag=SHARED_TAG;host_ticket=ticket(0); #1;check(!host_checked_member,"other ticket cannot combine with new slot epoch");
        host_ticket=ticket(1);host_valid=0;independent_fault=1;tick();
        check(host_checked_member&&transport_fault&&host_paid===2'b00,"fault does not change retained checked identity");
        check(retire_seen===2'b00&&!drained_now,"membership itself cannot retire or seal");

        new_case("paid unsuccessful report remains distinct from good checked ingest");
        arm(32'd0,32'd1,64'd0);
        prepare_slot(0);take_ingress(1);read_owned(1,0);read_owned(1,1);
        drive_ingest_report(1,4'd4,2'd2);ingest_rsp_ready=1;tick();
        {ingest_rsp_valid,ingest_rsp_ready}='0;drive_host(1);host_valid=0;
        #1;check(ingest_paid===2'b11&&terminal_failed&&!pair_intake_checked&&!host_checked_member,
                 "paid unsuccessful terminal never grants whole pair or failed slot membership");
        drive_host(0);host_valid=0;#1;
        check(host_checked_member,"other known successful member survives terminal diagnostic");
        $display("P202_CHECKED_LEDGER_WITNESS_PASS checks=%0d cases=%0d", checks, cases);""")

def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("--role",required=True,choices=INPUTS)
    p.add_argument("--source",required=True,type=Path)
    p.add_argument("--out",required=True,type=Path)
    a=p.parse_args()
    raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=INPUTS[a.role]:
        raise ValueError(f"unknown exact predecessor {a.role}")
    project={"board":board,"driver":driver,"unit":unit}[a.role](raw.decode())
    with a.out.open("xb") as out:
        out.write(project.encode())

if __name__=="__main__":
    main()

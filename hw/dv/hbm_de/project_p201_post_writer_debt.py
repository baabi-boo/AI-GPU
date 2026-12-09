#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Mount the real saved writer lane and challenge it with a prospective route."""
import argparse
from hashlib import sha256
from pathlib import Path

INPUTS = {
    "board": "86fcfb2c1ae46faefa8a5a60392fc8b6aa0102f46fb027aef77e0292f3496deb",
    "driver": "cd319744af0406fa89c79ca35e860bf177db748bc03e5e7c2fd5b9722bf31786",
}

def once(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f"missing or repeated exact route role {before!r}")
    result = text.replace(before, after, 1)
    if result.count(after) != 1 or result.replace(after, before, 1) != text:
        raise ValueError("route insertion cannot exactly recover source")
    return result

def board(text):
    text = once(text,"    input wire fourth_post_valid, fourth_post_rsp_ready,",
        """    input wire p201_prospective_warm_route,
    output wire [2:0] p201_writer_debt_lane, p201_issue_lane,
    output wire p201_writer_book, p201_writer_release,
    input wire fourth_post_valid, fourth_post_rsp_ready,""")
    text = once(text,"    wire master_req_ready, master_taken, master_result_valid;",
        """    wire master_req_ready, master_taken, master_result_valid;
    wire lower_req_ready, master_req_valid, master_result_ready;
    wire writer_lane_allowed, writer_lane_busy, writer_lane_fault, physical_writer_fault;
    assign writer_fault = physical_writer_fault || writer_lane_fault;
    wire [2:0] committed_issue_lane = (fourth_route === 1'b1) ? 3'b100 :
        ((fourth_route === 1'b0) ? ((third_route === 1'b1) ? 3'b010 :
            ((third_route === 1'b0) ? 3'b001 : 3'b000)) : 3'b000);
    assign p201_issue_lane = p201_prospective_warm_route ? 3'b001 : committed_issue_lane;
    wire [2:0] writer_return_lane = p201_writer_debt_lane;
    assign master_req_ready = writer_lane_allowed && lower_req_ready;
    assign master_req_valid = writer_lane_allowed ?
        (p201_issue_lane[2] ? fourth_req_valid : p201_issue_lane[1] ? third_req_valid : write_req_valid_p187) : 1'b0;
    VX_dxa_v2_b2_post_writer_debt_lane real_writer_debt (
        .clk, .reset, .selected_lane(p201_issue_lane),
        .writer_req_valid(master_req_valid), .writer_req_ready(lower_req_ready), .writer_taken(master_taken),
        .writer_result_valid(master_result_valid), .writer_result_ready(master_result_ready),
        .request_allowed(writer_lane_allowed), .debt_lane(p201_writer_debt_lane),
        .book_fire(p201_writer_book), .release_fire(p201_writer_release),
        .busy(writer_lane_busy), .protocol_fault(writer_lane_fault)
    );""")
    changes=(
        ("fourth_route && master_taken && master_taken_pair","writer_return_lane[2] && master_taken && master_taken_pair"),
        ("!third_route && master_req_ready","p201_issue_lane[0] && master_req_ready"),
        ("third_route && !fourth_route && master_req_ready","p201_issue_lane[1] && master_req_ready"),
        ("!third_route && master_taken","writer_return_lane[0] && master_taken"),
        ("third_route && !fourth_route && master_taken","writer_return_lane[1] && master_taken"),
        ("!third_route && master_result_valid","writer_return_lane[0] && master_result_valid"),
        ("third_route && !fourth_route && master_result_valid && third_result_offer",
         "writer_return_lane[1] && master_result_valid && third_result_offer"),
        (".req_valid(fourth_route ? fourth_req_valid : third_route ? third_req_valid : write_req_valid_p187),\n"
         "        .req_ready(master_req_ready),\n"
         "        .req_kind(third_route ? third_req_kind : write_req_kind_p187),\n"
         "        .req_pair(fourth_route),",
         ".req_valid(master_req_valid),\n"
         "        .req_ready(lower_req_ready),\n"
         "        .req_kind(p201_issue_lane[1] ? third_req_kind : write_req_kind_p187),\n"
         "        .req_pair(p201_issue_lane[2]),"),
        (".result_ready(fourth_route ? (fourth_result_ready && fourth_result_offer)\n"
         "                     : third_route ? (third_result_ready && third_result_offer) : write_result_take_p187),",
         ".result_ready(master_result_ready),"),
        (".idle(writer_idle), .protocol_fault(writer_fault), .axil(warm_axil)",
         ".idle(writer_idle), .protocol_fault(physical_writer_fault), .axil(warm_axil)"),
        ("    assign write_result_take_p187 = write_result_ready_p187 && result_allow_p187;",
         "    assign write_result_take_p187 = write_result_ready_p187 && result_allow_p187;\n"
         "    assign master_result_ready = writer_return_lane[2] ? (fourth_result_ready && fourth_result_offer) :\n"
         "        writer_return_lane[1] ? (third_result_ready && third_result_offer) :\n"
         "        writer_return_lane[0] ? write_result_take_p187 : 1'b0;"),
        ("    wire old_writer_rearm_quiet = writer_idle &&", "    wire old_writer_rearm_quiet = writer_idle && !writer_lane_busy &&"),
        ("        writer_idle && !third_busy && !warm_post_busy && !third_req_valid && !write_req_valid_p187 &&",
         "        writer_idle && !writer_lane_busy && !third_busy && !warm_post_busy && !third_req_valid && !write_req_valid_p187 &&"),
        (".lower_route_quiet(writer_idle && old_third_paid &&",
         ".lower_route_quiet(writer_idle && !writer_lane_busy && old_third_paid &&"),
        (".writer_req_valid(fourth_req_valid),.writer_req_ready(fourth_route && master_req_ready),",
         ".writer_req_valid(fourth_req_valid),.writer_req_ready(p201_issue_lane[2] && master_req_ready),"),
        (".writer_result_valid(fourth_route && master_result_valid && fourth_result_offer),",
         ".writer_result_valid(writer_return_lane[2] && master_result_valid && fourth_result_offer),"),
    )
    for before,after in changes:
        text=once(text,before,after)
    return text

def driver(text):
    return once(once(once(once(once(text,
        "    bool fifth_prior_b_error=false,fifth_post_requested=false,fifth_host_error=false,fifth_running=false;",
        "    bool fifth_prior_b_error=false,fifth_post_requested=false,fifth_host_error=false,fifth_running=false;\n"
        "    bool prospective_writer_probe=false;"),
        '            if(m=="fifth-post-ok"||m=="fifth-post-host-error") {',
        '            if(m=="post-debt-route-probe") prospective_writer_probe=true;\n'
        '            if(m=="fifth-post-ok"||m=="fifth-post-host-error"||m=="post-debt-route-probe") {'),
        "        d.fixture_hide_ledger_retire=0;\n        d.seed_valid=0;",
        "        d.fixture_hide_ledger_retire=0;\n        d.p201_prospective_warm_route=0;\n        d.seed_valid=0;"),
        '''        d.fourth_post_allow_lo_b=1;
        wait([&] { return fifth_b==1; },"real fifth LO B never paid");''',
        '''        if(prospective_writer_probe) {
            d.p201_prospective_warm_route=1;
            d.clk=0;d.eval();
            check(d.p201_issue_lane==1&&d.p201_writer_debt_lane==4&&d.fourth_post_stock_b_visible&&
                  !d.p201_writer_book&&!d.p201_writer_release&&!d.fourth_post_stock_b_paid,
                  "prospective warm selector altered or released held scoped writer debt");
        }
        d.fourth_post_allow_lo_b=1;
        if(prospective_writer_probe) {
            d.clk=0;d.eval();
            check(d.p201_issue_lane==1&&d.p201_writer_debt_lane==4&&d.p201_writer_release&&
                  d.fourth_post_stock_b_paid&&!d.p201_writer_book,
                  "held B ready must come only from the captured scoped lane");
        }
        wait([&] { return fifth_b==1; },"real fifth LO B never paid");
        if(prospective_writer_probe) {
            d.p201_prospective_warm_route=0;
            d.clk=0;d.eval();
            check(d.p201_writer_debt_lane==0&&!d.p201_writer_release&&fifth_b==1,
                  "exact captured lane did not clear after genuine paid B");
        }'''),
        '''                 <<" alloc_last_activated="<<unsigned(d.alloc_last_report_activated)<<'\\n';
        d.final();''',
        '''                 <<" alloc_last_activated="<<unsigned(d.alloc_last_report_activated)<<'\\n';
        if(prospective_writer_probe)
            std::cout<<"P201_WRITER_DEBT_ROUTE_PASS scoped_b="<<fifth_b<<" original_retires="<<fifth_host_retires<<'\\n';
        d.final();''')

def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("--role",required=True,choices=INPUTS)
    p.add_argument("--source",required=True,type=Path)
    p.add_argument("--out",required=True,type=Path)
    a=p.parse_args()
    raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=INPUTS[a.role]:
        raise ValueError(f"unknown exact predecessor {a.role}")
    project={"board":board,"driver":driver}[a.role](raw.decode())
    with a.out.open("xb") as out:
        out.write(project.encode())

if __name__=="__main__":
    main()

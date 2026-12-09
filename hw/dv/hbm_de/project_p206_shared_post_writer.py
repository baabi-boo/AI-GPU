#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Mount the actual composed shared writer and exercise wrong-lane readiness."""
import argparse
from hashlib import sha256
from pathlib import Path

ROLES={
    "board":"1d00bfcecc74bed6e3319a68b133939da9a66319df4a01f944b464d3d2363dce",
    "driver":"af069d7136698368519dd2ead3e5bb256df180f9972298328d47c5e94bd30e85",
}

def apply(text,pairs):
    for old,new in pairs:
        if text.count(old)!=1: raise ValueError(f"unknown exact shared writer role {old!r}")
        changed=text.replace(old,new,1)
        if changed.count(new)!=1 or changed.replace(new,old,1)!=text:
            raise ValueError("non-reversible shared writer binding")
        text=changed
    return text

def replace_region(text,first,end,new):
    if text.count(first)!=1 or text.count(end)!=1: raise ValueError("ambiguous old writer region")
    start=text.index(first); stop=text.index(end,start)
    return apply(text,((text[start:stop],new),))

def board(text):
    text=replace_region(text,"    wire master_req_ready, master_taken, master_result_valid;",
        "    wire [2:0] master_taken_kind, master_result_kind;",
        """    wire master_taken, master_result_valid, writer_lane_busy;
    wire [2:0] p206_req_ready, p206_taken, p206_result_valid;
    wire [2:0] committed_issue_lane = (fourth_route === 1'b1) ? 3'b100 :
        ((fourth_route === 1'b0) ? ((third_route === 1'b1) ? 3'b010 :
            ((third_route === 1'b0) ? 3'b001 : 3'b000)) : 3'b000);
    assign p201_issue_lane = p201_prospective_warm_route ? 3'b001 : committed_issue_lane;
""")
    text=replace_region(text,"    assign fourth_writer_taken = writer_return_lane[2] && master_taken && master_taken_pair;",
        "    wire old_writer_rearm_quiet = writer_idle",
        """    assign fourth_writer_taken = p206_taken[2] && master_taken_pair;
    assign fourth_writer_taken_hi = fourth_writer_taken && master_taken_hi;
    wire third_result_offer = master_result_kind == 3'd7 ? third_post_allow_lo_b : third_post_allow_hi_b;
    assign write_req_ready_p187 = p206_req_ready[0];
    assign third_req_ready = p206_req_ready[1];
    assign warm_post_writer_taken = p206_taken[0];
    assign third_post_writer_taken = p206_taken[1];
    assign warm_post_writer_taken_kind = master_taken_kind;
    assign third_post_writer_taken_kind = master_taken_kind;
    assign write_result_valid_p187 = p206_result_valid[0];
    assign write_result_kind_p187 = master_result_kind;
    assign write_result_bresp_p187 = master_result_bresp;
    assign third_result_valid = p206_result_valid[1] && third_result_offer;
    assign write_result_take_p187 = write_result_ready_p187 && result_allow_p187;
    VX_dxa_v2_b2_shared_post_writer warm_writer (
        .clk, .reset, .selected_lane(p201_issue_lane),
        .req_valid({fourth_req_valid,third_req_valid,write_req_valid_p187}), .req_ready(p206_req_ready),
        .fixed_kind({third_req_kind,write_req_kind_p187}), .req_half_hi(fourth_req_hi),
        .req_scope_epoch(fourth_req_epoch), .req_scope_base(fourth_req_base),
        .req_scope_first(fourth_req_first), .req_scope_last(fourth_req_last),
        .taken(p206_taken), .writer_taken(master_taken), .taken_kind(master_taken_kind),
        .taken_pair(master_taken_pair), .taken_half_hi(master_taken_hi),
        .taken_scope_epoch(master_taken_epoch), .taken_scope_last(master_taken_end),
        .result_valid(p206_result_valid), .writer_result_valid(master_result_valid),
        .result_ready({fourth_result_ready && fourth_result_offer,third_result_ready && third_result_offer,
                       write_result_take_p187 || p206_wrong_warm_ready}),
        .result_kind(master_result_kind), .result_bresp(master_result_bresp),
        .result_pair(master_result_pair), .result_half_hi(master_result_hi),
        .result_scope_epoch(master_result_epoch), .result_scope_last(master_result_end),
        .idle(writer_idle), .busy(writer_lane_busy), .protocol_fault(writer_fault),
        .debt_lane(p201_writer_debt_lane), .book_fire(p201_writer_book), .release_fire(p201_writer_release), .axil(warm_axil)
    );
""")
    return apply(text,(
        ("    input wire p201_prospective_warm_route,",
         "    input wire p201_prospective_warm_route, p206_wrong_warm_ready,"),
        (".writer_req_ready(p201_issue_lane[2] && master_req_ready),",
         ".writer_req_ready(p206_req_ready[2]),"),
        (".writer_result_valid(writer_return_lane[2] && master_result_valid && fourth_result_offer),",
         ".writer_result_valid(p206_result_valid[2] && fourth_result_offer),"),
    ))

def driver(text):
    return apply(text,(
        ("    unsigned dispatch_held_samples=0, dispatch_observed_take=0;",
         """    unsigned dispatch_held_samples=0, dispatch_observed_take=0;
    bool wrong_lane_ready_probe=false;
    unsigned wrong_ready_held=0, wrong_ready_intended_paid=0;"""),
        ('''            if(m=="dispatch-observation-hold") dispatch_observation_probe=true;''',
         '''            if(m=="wrong-lane-return-ready") wrong_lane_ready_probe=true;
            if(m=="dispatch-observation-hold") dispatch_observation_probe=true;'''),
        ('''               m=="stock-nonreusable-observed"||m=="dispatch-observation-hold") {''',
         '''               m=="stock-nonreusable-observed"||m=="dispatch-observation-hold"||m=="wrong-lane-return-ready") {'''),
        ('''        d.p201_prospective_warm_route=0;
        d.p202_omit_fifth_ingest_pay=0;''',
         '''        d.p201_prospective_warm_route=0;
        d.p206_wrong_warm_ready=0;
        d.p202_omit_fifth_ingest_pay=0;'''),
        ('''        d.fourth_post_allow_lo_b=1;
        if(prospective_writer_probe) {''',
         '''        if(wrong_lane_ready_probe) {
            d.p201_prospective_warm_route=1;d.p206_wrong_warm_ready=1;d.clk=0;d.eval();
            for(unsigned i=0;i<8;++i) {
                check(d.p201_issue_lane==1&&d.p201_writer_debt_lane==4&&d.fourth_post_stock_b_visible&&
                      !d.p201_writer_release&&!d.fourth_post_stock_b_paid&&!d.p201_writer_book&&!fifth_b,
                      "unowned warm readiness must not pay held original scoped B");
                ++wrong_ready_held;
                hold(1);
            }
        }
        d.fourth_post_allow_lo_b=1;
        if(wrong_lane_ready_probe) {
            d.clk=0;d.eval();
            check(d.p201_issue_lane==1&&d.p201_writer_debt_lane==4&&d.p201_writer_release&&
                  d.fourth_post_stock_b_paid&&!d.p201_writer_book&&!fifth_b,
                  "actual booked readiness did not pay its held original scoped B");
            ++wrong_ready_intended_paid;
        }
        if(prospective_writer_probe) {'''),
        ('''        wait([&] { return fifth_b==1; },"real fifth LO B never paid");
        if(prospective_writer_probe) {''',
         '''        wait([&] { return fifth_b==1; },"real fifth LO B never paid");
        if(wrong_lane_ready_probe) {
            d.p201_prospective_warm_route=0;d.p206_wrong_warm_ready=0;d.clk=0;d.eval();
            check(d.p201_writer_debt_lane==0&&!d.p201_writer_release&&fifth_b==1,
                  "owned payment failed to clear the original scoped debt exactly once");
        }
        if(prospective_writer_probe) {'''),
        ('''        std::cout<<"PASS p198_rearmed_scoped_post checks="<<checks<<" cycles="<<cycles''',
         '''        if(wrong_lane_ready_probe)
            check(wrong_ready_held==8&&wrong_ready_intended_paid==1&&fifth_host_retires==2,
                  "wrong-lane first scope proof did not finish both original fifth jobs");
        std::cout<<"PASS p198_rearmed_scoped_post checks="<<checks<<" cycles="<<cycles'''),
        ('''                     <<" accepted="<<dispatch_observed_take<<" original_retires="<<fifth_host_retires<<'\\n';
        }
        d.final();''',
         '''                     <<" accepted="<<dispatch_observed_take<<" original_retires="<<fifth_host_retires<<'\\n';
        }
        if(wrong_lane_ready_probe)
            std::cout<<"P206_SHARED_POST_WRITER_PASS wrong_ready_samples="<<wrong_ready_held
                     <<" owned_payment="<<wrong_ready_intended_paid<<" original_retires="<<fifth_host_retires<<'\\n';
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
        raise ValueError(f"unknown measured shared writer predecessor: {args.role}")
    selected={"board":board,"driver":driver}[args.role](raw.decode())
    with args.out.open("xb") as out:
        out.write(selected.encode())

if __name__=="__main__":
    main()

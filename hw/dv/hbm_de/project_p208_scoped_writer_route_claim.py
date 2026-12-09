#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind the tracked first scoped route claimant into the optional mounted bench."""
import argparse
from hashlib import sha256
from pathlib import Path


def edit(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"ambiguous route-claim projection anchor: {old[:80]!r}")
    return source.replace(old, new)


def board(s):
    s = edit(s, "    input wire p201_prospective_warm_route, p206_wrong_warm_ready,",
             "    input wire p201_prospective_warm_route, p206_wrong_warm_ready,\n"
             "    input wire p208_release_retained_activation,\n"
             "    output wire p208_claim_fire,")
    s = edit(s, "    logic fourth_route_q, fourth_checked_q;", "    logic fourth_checked_q;")
    first = s.index("    // The AXI-Lite mux can transition only once, on the real earlier scope.")
    last = s.index("    wire checked_scope_witness", first)
    old = s[first:last]
    s = edit(s, old, """    wire p208_claim_fault = handoff_fault || writer_fault || metadata_protocol_fault ||
        ledger_protocol_fault || ledger_transport_fault || ledger_terminal_failed;
    VX_dxa_v2_b2_scoped_writer_route_claim initial_scoped_writer_route (
        .clk, .reset, .independent_fault(p208_claim_fault), .generation_count(alloc_generation_count),
        .activate_report_valid(alloc_last_report_valid),
        .activate_report_activated(alloc_last_report_activated && p208_release_retained_activation),
        .activate_report_from_epoch(alloc_last_report_from_epoch),
        .activate_report_to_epoch(alloc_last_report_to_epoch),
        .current_live(alloc_current_live), .current_identity(allocation_identity),
        .current_epoch(alloc_current_epoch), .current_base(alloc_current_base),
        .previous_valid(alloc_previous_valid), .previous_epoch(alloc_previous_epoch),
        .previous_last(alloc_previous_last), .seal_valid(ledger_sealed),
        .seal_epoch(ledger_sealed_epoch), .seal_end(ledger_sealed_end_ticket), .retired_tail,
        .warm_route(warm_post_route), .third_route, .third_host_allow, .third_epoch, .writer_idle,
        .writer_pending({writer_lane_busy,master_taken,master_result_valid,
                         warm_axil.awvalid,warm_axil.wvalid,warm_axil.bvalid}),
        .old_pending({warm_post_busy,third_busy,write_req_valid_p187,third_req_valid,
                      raw_host_valid,dispatch_owed}),
        .scoped_route(fourth_route), .claim_fire(p208_claim_fire)
    );
""")
    s = edit(s, """            fourth_route_q <= 1'b0;
            fourth_checked_q <= 1'b0;
        end else if (reset === 1'b0) begin
            if (safe_writer_transition) fourth_route_q <= 1'b1;
            fourth_checked_q <= actual_pair_checked;
        end
    end
    assign fourth_route = fourth_route_q;""","""            fourth_checked_q <= 1'b0;
        end else if (reset === 1'b0) begin
            fourth_checked_q <= actual_pair_checked;
        end
    end""")
    return s


def driver(s):
    s = edit(s, "    bool wrong_lane_ready_probe=false;",
             "    bool wrong_lane_ready_probe=false, route_claim_probe=false;\n"
             "    unsigned route_claim_held=0, route_claim_events=0;")
    s = edit(s, '            if(m=="wrong-lane-return-ready") wrong_lane_ready_probe=true;',
             '            if(m=="wrong-lane-return-ready") wrong_lane_ready_probe=true;\n'
             '            if(m=="retained-activation-claim") route_claim_probe=true;')
    s = edit(s, 'm=="stock-nonreusable-observed"||m=="dispatch-observation-hold"||m=="wrong-lane-return-ready") {',
             'm=="stock-nonreusable-observed"||m=="dispatch-observation-hold"||m=="wrong-lane-return-ready") {')
    s = edit(s, '            if(m=="fourth-post-ok"||m=="fourth-post-host-error") {',
             '            if(m=="fourth-post-ok"||m=="fourth-post-host-error"||m=="retained-activation-claim") {')
    s = edit(s, "        d.p206_wrong_warm_ready=0;",
             "        d.p206_wrong_warm_ready=0;d.p208_release_retained_activation=1;")
    s = edit(s, '        d.publish_valid=0;d.rotate_rsp_ready=1;\n'
                '        wait([&] {return fourth_reports==1;}, "fourth original result was not paid");',
             '        d.publish_valid=0;d.rotate_rsp_ready=1;\n'
             '        if(route_claim_probe) d.p208_release_retained_activation=0;\n'
             '        wait([&] {return fourth_reports==1;}, "fourth original result was not paid");')
    s = edit(s, '            fourth_active=true;\n            if(fourth_post_requested) {', '''            fourth_active=true;
            if(route_claim_probe) {
                for(unsigned i=0;i<hold_edges;++i) {
                    d.clk=0;d.eval();
                    check(d.alloc_last_report_activated&&d.alloc_current_live&&d.alloc_generation_count==4&&
                          d.alloc_previous_valid&&d.alloc_previous_epoch==repeat_epoch&&d.alloc_previous_last==384&&
                          d.third_route&&d.third_host_allow&&d.ledger_sealed_end_ticket==384&&
                          d.retired_tail==384&&d.fourth_actual_stock_tail==384&&
                          !d.p208_claim_fire&&!d.fourth_route&&!d.fourth_writer_taken&&
                          !d.fourth_post_aw_fire&&!d.fourth_post_w_fire&&!d.fourth_post_stock_b_visible,
                          "withheld retained activation alone must not claim the initial scoped writer");
                    ++route_claim_held;
                    tick();
                }
                d.p208_release_retained_activation=1;
                d.clk=0;d.eval();
                check(d.p208_claim_fire&&!d.fourth_route,
                      "restoring the original retained activation must produce the one exact pre-edge claim");
                tick();
                check(d.fourth_route&&!d.p208_claim_fire,
                      "initial scoped route must register exactly once on the actual claim edge");
                ++route_claim_events;
            }
            if(fourth_post_requested) {''')
    i = s.index("        if(wrong_lane_ready_probe)\n", s.index('<<" mode="'))
    old = s[i:s.index("\n", s.index(";",i))+1]
    return edit(s, old, old+'''        if(route_claim_probe)
            std::cout << "P208_ROUTE_CLAIM_PASS held=" << route_claim_held
                      << " claim_events=" << route_claim_events << " original_retires=" << scoped_retires << '\\n';
''')


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--role",choices=("board","driver"),required=True)
    ap.add_argument("--source",type=Path,required=True)
    ap.add_argument("--out",type=Path,required=True)
    a=ap.parse_args()
    raw=a.source.read_bytes()
    expected={"board":"55b8788516b7c71476cf0943de681e5c0426e0b401441f9821b09bc888b23974",
              "driver":"7d779aaced5139b5c8d2fa32fee2fc5ff3dcac6b5f2268cbb5bc5dcedd617e7f"}
    if sha256(raw).hexdigest()!=expected[a.role]:
        raise ValueError("exact incoming P206 projection changed")
    with a.out.open("x") as out:
        out.write({"board":board,"driver":driver}[a.role](raw.decode()))


if __name__=="__main__":
    main()

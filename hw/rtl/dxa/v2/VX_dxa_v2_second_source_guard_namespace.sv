// SPDX-License-Identifier: Apache-2.0

// Only the second owner traverses this bridge. The first transport is heard
// passively at the existing post-route Guard socket, never intercepted.
// Client, adapter-internal, Guard-client and PHY tags are distinct domains.
module VX_dxa_v2_second_source_guard_namespace (
    input wire clk, reset,
    input wire first_close_take, second_route_live,
    input wire [1:0] first_req_valid, first_req_take, first_rsp_valid, first_rsp_take,
    input wire [1:0][1:0] first_req_op, first_rsp_op,
    input wire [1:0][7:0] first_req_tag, first_rsp_tag,
    input wire source_start_take,
    input wire [31:0] source_bytes,
    input wire [127:0] source_cfg_classes,
    output wire first_namespace_ready, source_budget_ok, protocol_fault,
    output wire [1:0][255:0] retired_guard_full, current_guard_full,
    output wire [1:0][127:0] retired_guard_classes,
    output wire [1:0] slot_idle, foreign_head,

    input wire [1:0] adapter_req_valid, adapter_rsp_ready,
    output wire [1:0] adapter_req_ready, adapter_rsp_valid,
    input wire [1:0][1:0] adapter_req_op,
    input wire [1:0][24:0] adapter_req_beat,
    input wire [1:0][7:0] adapter_req_tag,
    input wire [1:0][511:0] adapter_req_data,
    input wire [1:0][63:0] adapter_req_strobe,
    output wire [1:0][1:0] adapter_rsp_op,
    output wire [1:0][7:0] adapter_rsp_tag,
    output wire [1:0][511:0] adapter_rsp_data,
    output wire [1:0] adapter_rsp_corrected, adapter_rsp_error,

    output wire [1:0] guard_req_valid, guard_rsp_ready,
    input wire [1:0] guard_req_ready, guard_rsp_valid,
    output wire [1:0][1:0] guard_req_op,
    output wire [1:0][24:0] guard_req_beat,
    output wire [1:0][7:0] guard_req_tag,
    output wire [1:0][511:0] guard_req_data,
    output wire [1:0][63:0] guard_req_strobe,
    input wire [1:0][1:0] guard_rsp_op,
    input wire [1:0][7:0] guard_rsp_tag,
    input wire [1:0][511:0] guard_rsp_data,
    input wire [1:0] guard_rsp_corrected, guard_rsp_error
);
    localparam logic [1:0] READ = 2'd0;
    wire live = reset === 1'b0;
    wire selected = second_route_live === 1'b1;
    wire [1:0] first_debt, first_bad, retag_bad;
    wire [1:0][6:0] free_count;
    logic first_frozen_q, started_q, fault_q;
    logic [127:0] reserved_q;

    function automatic bit known(input logic parity);
        return parity === 1'b0 || parity === 1'b1;
    endfunction

    // A lane may genuinely have no earlier takes. The exact paid first
    // source close plus no offered or booked first debt freezes both tables.
    // At least one measured earlier READ is required for this one-source path.
    wire first_quiet = {first_req_valid,first_req_take,first_rsp_valid,first_rsp_take,first_debt} === '0;
    wire freeze = live && !selected && !first_frozen_q && first_close_take === 1'b1 &&
        first_quiet && retired_guard_full != '0;
    assign first_namespace_ready = live && first_frozen_q && selected && !fault_q;
    // The untouched feeder issues floor(bytes/8) full fragments plus at most
    // three aligned fragments per end. Charge that whole maximum to each lane.
    wire [31:0] max_fragments = (source_bytes >> 3) + 32'd6;
    assign source_budget_ok = first_namespace_ready && !started_q && known(^source_bytes)
        && source_bytes != 0 && source_bytes <= 32'd192 && known(^source_cfg_classes)
        && $countones(source_cfg_classes) == 4 && source_cfg_classes[0] === 1'b0
        && 32'(free_count[0]) >= max_fragments && 32'(free_count[1]) >= max_fragments;
    wire start = source_start_take === 1'b1 && source_budget_ok;
    assign protocol_fault = live && fault_q;

    always_ff @(posedge clk) begin
        if (reset === 1'b1) {first_frozen_q,started_q,fault_q,reserved_q} <= '0;
        else if (live) begin
            if (freeze) first_frozen_q <= 1'b1;
            if (start) {started_q,reserved_q} <= {1'b1,source_cfg_classes};
            if ((first_close_take !== 1'b0 && !freeze) || (selected && !first_frozen_q)
                    || (!selected && first_frozen_q && !first_quiet)
                    || (source_start_take !== 1'b0 && !start) || (|first_bad) || (|retag_bad))
                fault_q <= 1'b1;
        end
    end

    for (genvar lane=0; lane<2; ++lane) begin : g_lane
        localparam logic ODD = 1'(lane);
        logic [255:0] retired_full_q, current_full_q;
        logic [127:0] retired_class_q;
        logic first_owed_q, owed_q;
        logic [7:0] first_tag_q, inner_tag_q, outer_tag_q;
        logic [6:0] next_q, chosen, free_slots;
        assign first_debt[lane] = first_owed_q;
        assign retired_guard_full[lane] = retired_full_q;
        assign retired_guard_classes[lane] = retired_class_q;
        assign current_guard_full[lane] = current_full_q;
        assign free_count[lane] = free_slots;

        // First may repeat exact client tags, but cannot hide two
        // simultaneous obligations on the same first logical lane.
        wire earlier = live && !selected && !first_frozen_q;
        wire first_book = earlier && first_req_take[lane] === 1'b1 && first_req_valid[lane] === 1'b1
            && !first_owed_q && first_req_op[lane] === READ && known(^first_req_tag[lane]);
        wire first_head = earlier && first_owed_q && first_rsp_valid[lane] === 1'b1
            && first_rsp_op[lane] === READ && first_rsp_tag[lane] === first_tag_q;
        wire first_pay = first_head && first_rsp_take[lane] === 1'b1;
        assign first_bad[lane] = earlier && ((first_req_take[lane] !== 1'b0 && !first_book)
            || (first_rsp_valid[lane] !== 1'b0 && !first_head) || (first_rsp_take[lane] !== 1'b0 && !first_pay));

        // Disjoint low-seven even/odd classes identify concurrent lanes.
        // The cursor advances only on the actual lower take. It never wraps
        // or changes on a stalled offer, and the reserved mask is frozen.
        always_comb begin
            chosen = 7'd64;
            free_slots = '0;
            for (int i = 0; i < 64; ++i) begin
                if ((i != 0 || ODD) && retired_class_q[{6'(i),ODD}] === 1'b0) begin
                    if (source_cfg_classes[{6'(i),ODD}] === 1'b0)
                        free_slots = free_slots + 7'd1;
                    if (chosen == 7'd64 && 7'(i) >= next_q && reserved_q[{6'(i),ODD}] === 1'b0)
                        chosen = 7'(i);
                end
            end
        end
        wire valid_shape = adapter_req_op[lane] === READ && known(^adapter_req_tag[lane])
            && (adapter_req_beat[lane] === 25'd9 || adapter_req_beat[lane] === 25'd10
                || adapter_req_beat[lane] === 25'd11)
            && {adapter_req_data[lane],adapter_req_strobe[lane]} === '0;
        wire install_owned = live && selected && started_q;
        wire valid_offer = install_owned && !owed_q && valid_shape && chosen != 7'd64;
        wire offer = valid_offer && adapter_req_valid[lane] === 1'b1;
        wire take = offer && guard_req_ready[lane] === 1'b1;
        wire head = install_owned && guard_rsp_valid[lane] === 1'b1;
        wire matched = head && owed_q && guard_rsp_op[lane] === READ && guard_rsp_tag[lane] === outer_tag_q;
        wire answered = head && adapter_rsp_ready[lane] === 1'b1;
        wire pay = answered && matched;

        assign guard_req_valid[lane] = offer;
        assign adapter_req_ready[lane] = valid_offer && guard_req_ready[lane] === 1'b1;
        assign guard_req_op[lane] = offer ? adapter_req_op[lane] : '0;
        assign guard_req_beat[lane] = offer ? adapter_req_beat[lane] : '0;
        assign guard_req_data[lane] = offer ? adapter_req_data[lane] : '0;
        assign guard_req_strobe[lane] = offer ? adapter_req_strobe[lane] : '0;
        assign guard_req_tag[lane] = offer ? {1'b1,chosen[5:0],ODD} : '0;
        assign guard_rsp_ready[lane] = install_owned && adapter_rsp_ready[lane] === 1'b1;
        assign adapter_rsp_valid[lane] = install_owned && guard_rsp_valid[lane] === 1'b1;
        // Forward the actual foreign head using a known-invalid op/tag to
        // the stock fault path. Never pass its old full tag through, which
        // might equal the adapter's internal owed token. Only true debt pays.
        assign adapter_rsp_op[lane] = matched ? guard_rsp_op[lane] :
            adapter_rsp_valid[lane] ? 2'd3 : '0;
        assign adapter_rsp_tag[lane] = matched ? inner_tag_q :
            adapter_rsp_valid[lane] ? ~inner_tag_q : '0;
        assign adapter_rsp_data[lane] = matched ? guard_rsp_data[lane] : '0;
        assign adapter_rsp_corrected[lane] = matched && guard_rsp_corrected[lane];
        assign adapter_rsp_error[lane] = matched && guard_rsp_error[lane];
        assign slot_idle[lane] = live && {adapter_req_valid[lane],guard_req_valid[lane],
            guard_rsp_valid[lane],owed_q} === '0;
        assign foreign_head[lane] = selected && guard_rsp_valid[lane] !== 1'b0 && !matched;
        assign retag_bad[lane] = (selected && adapter_req_valid[lane] !== 1'b0 && !offer) || foreign_head[lane];

        always_ff @(posedge clk) begin
            if (reset === 1'b1) begin
                {retired_full_q,current_full_q,retired_class_q,first_owed_q,owed_q,
                    first_tag_q,inner_tag_q,outer_tag_q,next_q} <= '0;
            end else if (live) begin
                if (first_book) begin
                    first_owed_q <= 1'b1;
                    first_tag_q <= first_req_tag[lane];
                    retired_full_q[first_req_tag[lane]] <= 1'b1;
                    retired_class_q[first_req_tag[lane][6:0]] <= 1'b1;
                end else if (first_pay) first_owed_q <= 1'b0;
                if (take) begin
                    owed_q <= 1'b1;
                    {inner_tag_q,outer_tag_q} <= {adapter_req_tag[lane],guard_req_tag[lane]};
                    current_full_q[guard_req_tag[lane]] <= 1'b1;
                    next_q <= chosen + 7'd1;
                end else if (pay) owed_q <= 1'b0;
            end
        end

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (!live)
            offer && !take |=> offer && $stable({guard_req_op[lane],guard_req_beat[lane],guard_req_tag[lane],
                guard_req_data[lane],guard_req_strobe[lane]}));
        assert property (@(posedge clk) disable iff (!live)
            take |-> !retired_class_q[guard_req_tag[lane][6:0]] && !current_full_q[guard_req_tag[lane]]);
        assert property (@(posedge clk) disable iff (!live)
            answered && !matched && owed_q |=> owed_q);
`endif
    end
endmodule

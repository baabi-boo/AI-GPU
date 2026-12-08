// SPDX-License-Identifier: Apache-2.0
//
// Optional whole-frame reader for one immutable protected 128-byte source.
// The accepted command authorizes both touched physical beats now. This is
// not stock c6 demand lookahead, a cache, decoder, release, or replay filter.
// A single registered guard port may owe two full READs with distinct tags.
module VX_dxa_v2_guarded_frame_pair_reader #(
    parameter integer GUARD_TAG_WIDTH = 8
) (
    input  wire                         clk,
    input  wire                         reset,
    input  wire                         media_open,
    input  wire                         scope_lease_active,
    input  wire                         scope_transport_fault,
    input  wire                         scope_slot,
    input  wire [31:0]                  scope_source_epoch,
    input  wire [31:0]                  scope_group_epoch,
    input  wire [31:0]                  scope_source_base,
    input  wire [31:0]                  scope_source_end,

    input  wire                         cmd_valid,
    output wire                         cmd_ready,
    input  wire [31:0]                  cmd_frame_base,
    input  wire [7:0]                   cmd_frame_bytes,

    output wire                         out_valid,
    input  wire                         out_ready,
    output wire [25:0]                  out_beat,
    output wire [511:0]                 out_data,
    output wire [63:0]                  out_strobe,
    output wire                         out_corrected,
    output wire                         out_last,

    output wire                         rsp_valid,
    input  wire                         rsp_ready,
    output wire [1:0]                   rsp_status,
    output wire                         rsp_slot,
    output wire [31:0]                  rsp_source_epoch,
    output wire [31:0]                  rsp_group_epoch,
    output wire [31:0]                  rsp_source_base,
    output wire [31:0]                  rsp_source_end,
    output wire [31:0]                  rsp_frame_base,
    output wire [7:0]                   rsp_frame_bytes,
    output wire [7:0]                   rsp_prefix_bytes,
    output wire [1:0]                   rsp_issued_mask,
    output wire [1:0]                   rsp_paid_mask,
    output wire [1:0]                   rsp_corrected_mask,

    output wire                         guard_req_valid,
    input  wire                         guard_req_ready,
    output wire [1:0]                   guard_req_op,
    output wire [25:0]                  guard_req_beat,
    output wire [GUARD_TAG_WIDTH-1:0]    guard_req_tag,
    output wire [511:0]                 guard_req_data,
    output wire [63:0]                  guard_req_strobe,
    input  wire                         guard_rsp_valid,
    output wire                         guard_rsp_ready,
    input  wire [1:0]                   guard_rsp_op,
    input  wire [GUARD_TAG_WIDTH-1:0]    guard_rsp_tag,
    input  wire [511:0]                 guard_rsp_data,
    input  wire                         guard_rsp_corrected,
    input  wire                         guard_rsp_error,

    output wire                         active,
    output wire                         parked,
    output wire                         protocol_fault,
    output wire [1:0]                   owed_mask
);
    localparam logic [1:0] READ = 2'd0;
    localparam logic [1:0] OK = 2'd0, BAD_SPAN = 2'd1, MEDIA = 2'd2, TRANSPORT = 2'd3;
    localparam logic [32:0] LOW_HALF_END = 33'h0_8000_0000;
    if (GUARD_TAG_WIDTH < 1) begin : g_bad_tag
        initial $fatal(1, "guarded frame pair reader: need two distinct READ tags");
    end

    typedef enum logic [1:0] {IDLE, RUN, REPORT, PARK} state_t;
    state_t state_q;
    logic slot_q;
    logic [31:0] source_epoch_q, group_epoch_q, source_base_q, source_end_q, frame_base_q;
    logic [7:0] frame_bytes_q, prefix_bytes_q;
    logic [1:0] status_q, needed_q, issued_q, paid_q, emitted_q, prefix_corrected_q;
    logic [1:0] media_error_q, result_corrected_q;
    logic [1:0][63:0] strobe_q;
    logic [1:0][511:0] result_data_q;

    logic issue_valid_q, issue_half_q, output_valid_q, output_half_q;
    logic protocol_fault_q, refused_head_q;

    // All physical address and frame-end checks precede 25-to-26 projection.
    // Alignment then makes the low frame offset relative to this exact grant.
    wire [32:0] source_end_w = {1'b0, scope_source_base} + 33'd128;
    wire [32:0] frame_end_w = {1'b0, cmd_frame_base} + 33'(cmd_frame_bytes);
    wire span_ok = scope_source_base[6:0] == 0 && source_end_w <= LOW_HALF_END
                 && {1'b0, scope_source_end} == source_end_w
                 && cmd_frame_bytes != 0 && cmd_frame_bytes <= 8'd128
                 && cmd_frame_base >= scope_source_base && frame_end_w <= source_end_w;
    wire [6:0] frame_offset = cmd_frame_base[6:0];
    wire [8:0] frame_limit = 9'(frame_offset) + 9'(cmd_frame_bytes);
    wire [1:0][63:0] planned_strobe;
    for (genvar h = 0; h < 2; ++h) begin : g_plan
        for (genvar b = 0; b < 64; ++b) begin : g_byte
            localparam logic [6:0] BYTE_OFFSET = 7'(64*h+b);
            if (h == 1 && b == 63) begin : g_final_byte
                // The 7-bit first offset cannot exceed byte 127.
                assign planned_strobe[h][b] = 9'(BYTE_OFFSET) < frame_limit;
            end else begin : g_other_byte
                assign planned_strobe[h][b] = BYTE_OFFSET >= frame_offset
                                            && 9'(BYTE_OFFSET) < frame_limit;
            end
        end
    end
    wire [1:0] planned_needed = {|planned_strobe[1], |planned_strobe[0]};

    // Full epochs stay in the local receipt. The finite tags alone cannot
    // authenticate a replay after reuse. group_epoch_q is also the strictly
    // increasing admission floor until coordinated reset.
    wire [GUARD_TAG_WIDTH-1:0] tag_lo = GUARD_TAG_WIDTH'(group_epoch_q) << 1;
    wire [GUARD_TAG_WIDTH-1:0] tag_hi = tag_lo | GUARD_TAG_WIDTH'(1);
    wire [25:0] first_beat = {1'b0, source_base_q[30:6]};
    assign active = !reset && (state_q == RUN || state_q == REPORT);
    wire owner_exact = scope_slot == slot_q && scope_source_epoch == source_epoch_q
                    && scope_group_epoch == group_epoch_q && scope_source_base == source_base_q
                    && scope_source_end == source_end_q;
    wire owner_fault_now = active && (!media_open || !scope_lease_active
                                      || scope_transport_fault || !owner_exact);

    // Only a previously accepted guard request makes this bit an owed return.
    // The real mounted guard's responses are registered. A refused head
    // cannot become a match merely because an old held request takes later.
    assign owed_mask = !reset ? issued_q & ~paid_q : '0;
    wire reply_low = owed_mask[0] && guard_rsp_tag == tag_lo;
    wire reply_high = owed_mask[1] && guard_rsp_tag == tag_hi;
    wire reply_canonical = !guard_rsp_error || (!guard_rsp_corrected && guard_rsp_data == 0);
    assign guard_rsp_ready = !reset && state_q == RUN && !refused_head_q &&
                             guard_rsp_op == READ && (reply_low ^ reply_high) && reply_canonical;
    wire receive = guard_rsp_valid && guard_rsp_ready;
    wire refuse_now = !reset && guard_rsp_valid && !guard_rsp_ready;
    wire transport_now = owner_fault_now || refuse_now;
    assign protocol_fault = !reset && (protocol_fault_q || transport_now);
    assign parked = !reset && (state_q == PARK || refused_head_q || (state_q == IDLE && protocol_fault));
    wire media_now = receive && guard_rsp_error;

    assign cmd_ready = !reset && state_q == IDLE && media_open && scope_lease_active
                      && !scope_transport_fault && !protocol_fault
                      && scope_source_epoch != 0 && scope_group_epoch > group_epoch_q;
    wire cmd_fire = cmd_valid && cmd_ready;

    // A fresh escrow is vetoed by a current error, not just its stored bit.
    // A previously exposed request is not gated by newer media/scope faults.
    wire [1:0] unissued = needed_q & ~issued_q;
    wire can_offer = state_q == RUN && !issue_valid_q && (|unissued)
                   && !(|media_error_q) && !media_now && !protocol_fault;
    assign guard_req_valid = !reset && issue_valid_q;
    assign guard_req_op = READ;
    assign guard_req_beat = guard_req_valid ? first_beat + 26'(issue_half_q) : '0;
    assign guard_req_tag = guard_req_valid ? (issue_half_q ? tag_hi : tag_lo) : '0;
    assign guard_req_data = '0;
    assign guard_req_strobe = '0;
    wire issue = guard_req_valid && guard_req_ready;

    // A later paid beat can wait while the oldest beat is owed or stalled.
    // An errored beat never enters this eligibility test, so no younger
    // payload can pass it. A newer error does not erase older good bytes.
    wire [1:0] pending_output = needed_q & ~emitted_q;
    wire emit_half = !pending_output[0];
    wire can_emit = state_q == RUN && !output_valid_q && !protocol_fault
                  && (|pending_output) && paid_q[emit_half] && !media_error_q[emit_half];
    wire [63:0] selected_strobe = strobe_q[output_half_q];
    wire [511:0] selected_data = result_data_q[output_half_q];
    wire [511:0] masked_output;
    for (genvar b = 0; b < 64; ++b) begin : g_mask_output
        assign masked_output[8*b+:8] = selected_strobe[b] ? selected_data[8*b+:8] : '0;
    end
    assign out_valid = !reset && output_valid_q;
    assign out_beat = out_valid ? first_beat + 26'(output_half_q) : '0;
    assign out_data = out_valid ? masked_output : '0;
    assign out_strobe = out_valid ? selected_strobe : '0;
    assign out_corrected = out_valid && result_corrected_q[output_half_q];
    assign out_last = out_valid && (output_half_q || !needed_q[1]);
    wire deliver = out_valid && out_ready;

    // Output masks count only accepted bytes. Guard masks concern real
    // boundary requests/returns, not inferred native/physical command counts.
    wire settled = !issue_valid_q && owed_mask == 0 && !output_valid_q;
    wire finished_good = settled && emitted_q == needed_q && paid_q == needed_q;
    wire finished_bad = settled && !can_emit && (protocol_fault || (|media_error_q));
    assign rsp_valid = !reset && state_q == REPORT;
    assign rsp_status = rsp_valid ? status_q : '0;
    assign rsp_slot = rsp_valid && slot_q;
    assign rsp_source_epoch = rsp_valid ? source_epoch_q : '0;
    assign rsp_group_epoch = rsp_valid ? group_epoch_q : '0;
    assign rsp_source_base = rsp_valid ? source_base_q : '0;
    assign rsp_source_end = rsp_valid ? source_end_q : '0;
    assign rsp_frame_base = rsp_valid ? frame_base_q : '0;
    assign rsp_frame_bytes = rsp_valid ? frame_bytes_q : '0;
    assign rsp_prefix_bytes = rsp_valid ? prefix_bytes_q : '0;
    assign rsp_issued_mask = rsp_valid ? issued_q : '0;
    assign rsp_paid_mask = rsp_valid ? paid_q : '0;
    assign rsp_corrected_mask = rsp_valid ? prefix_corrected_q : '0;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            slot_q <= 1'b0;
            source_epoch_q <= '0;
            group_epoch_q <= '0;
            source_base_q <= '0;
            source_end_q <= '0;
            frame_base_q <= '0;
            frame_bytes_q <= '0;
            prefix_bytes_q <= '0;
            status_q <= OK;
            needed_q <= '0;
            issued_q <= '0;
            paid_q <= '0;
            emitted_q <= '0;
            prefix_corrected_q <= '0;
            media_error_q <= '0;
            result_corrected_q <= '0;
            strobe_q <= '0;
            result_data_q <= '0;
            issue_valid_q <= 1'b0;
            issue_half_q <= 1'b0;
            output_valid_q <= 1'b0;
            output_half_q <= 1'b0;
            protocol_fault_q <= 1'b0;
            refused_head_q <= 1'b0;
        end else begin
            if (transport_now)
                protocol_fault_q <= 1'b1;
            if (refuse_now)
                refused_head_q <= 1'b1;

            case (state_q)
                IDLE: if (cmd_fire) begin
                    slot_q <= scope_slot;
                    source_epoch_q <= scope_source_epoch;
                    group_epoch_q <= scope_group_epoch;
                    source_base_q <= scope_source_base;
                    source_end_q <= scope_source_end;
                    frame_base_q <= cmd_frame_base;
                    frame_bytes_q <= cmd_frame_bytes;
                    prefix_bytes_q <= '0;
                    status_q <= span_ok ? OK : BAD_SPAN;
                    needed_q <= span_ok ? planned_needed : '0;
                    issued_q <= '0;
                    paid_q <= '0;
                    emitted_q <= '0;
                    prefix_corrected_q <= '0;
                    media_error_q <= '0;
                    result_corrected_q <= '0;
                    strobe_q <= planned_strobe;
                    state_q <= span_ok ? RUN : REPORT;
                end
                RUN: begin
                    if (issue) begin
                        issued_q[issue_half_q] <= 1'b1;
                        issue_valid_q <= 1'b0;
                    end else if (can_offer) begin
                        issue_half_q <= !unissued[0];
                        issue_valid_q <= 1'b1;
                    end
                    if (receive) begin
                        paid_q[reply_high] <= 1'b1;
                        media_error_q[reply_high] <= guard_rsp_error;
                        result_corrected_q[reply_high] <= guard_rsp_corrected;
                        result_data_q[reply_high] <= guard_rsp_data;
                    end
                    if (deliver) begin
                        prefix_bytes_q <= prefix_bytes_q + 8'($countones(selected_strobe));
                        prefix_corrected_q[output_half_q] <= result_corrected_q[output_half_q];
                        emitted_q[output_half_q] <= 1'b1;
                        output_valid_q <= 1'b0;
                    end else if (can_emit) begin
                        output_half_q <= emit_half;
                        output_valid_q <= 1'b1;
                    end
                    if (finished_bad || finished_good) begin
                        status_q <= protocol_fault ? TRANSPORT : (|media_error_q) ? MEDIA : OK;
                        state_q <= REPORT;
                    end
                end
                REPORT: if (rsp_ready) begin
                    // An already exposed receipt remains unchanged after a
                    // later fault; the independent live diagnostic still
                    // denies future admission. This leaf never releases a lease.
                    state_q <= protocol_fault || status_q == MEDIA || status_q == TRANSPORT
                             ? PARK : IDLE;
                end
                PARK: begin end
                default: state_q <= PARK;
            endcase
        end
    end

`ifndef SYNTHESIS
    assert property (@(posedge clk) disable iff (reset)
        cmd_valid && !cmd_ready |=> cmd_valid &&
        $stable({scope_slot, scope_source_epoch, scope_group_epoch, scope_source_base, scope_source_end,
                 cmd_frame_base, cmd_frame_bytes}));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !guard_req_ready |=> guard_req_valid &&
        $stable({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        out_valid && !out_ready |=> out_valid &&
        $stable({out_beat, out_data, out_strobe, out_last, out_corrected}));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid &&
        $stable({rsp_status, rsp_slot, rsp_source_epoch, rsp_group_epoch, rsp_source_base, rsp_source_end,
                 rsp_frame_base, rsp_frame_bytes, rsp_prefix_bytes,
                 rsp_issued_mask, rsp_paid_mask, rsp_corrected_mask}));
    assert property (@(posedge clk) disable iff (reset)
        refused_head_q |-> !guard_rsp_ready && protocol_fault);
    assert property (@(posedge clk) disable iff (reset)
        receive |-> state_q == RUN && (reply_low ^ reply_high) && reply_canonical);
    assert property (@(posedge clk) disable iff (reset)
        issue |-> state_q == RUN && needed_q[issue_half_q] && !issued_q[issue_half_q] && !guard_req_beat[25]);
    assert property (@(posedge clk) disable iff (reset)
        out_valid |-> needed_q[output_half_q] && paid_q[output_half_q] && !media_error_q[output_half_q]
                      && (output_half_q ? !needed_q[0] || emitted_q[0] : !emitted_q[1]));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid |-> owed_mask == 0 && !guard_req_valid && !out_valid && rsp_issued_mask == rsp_paid_mask);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_status == OK |-> rsp_prefix_bytes == frame_bytes_q && emitted_q == needed_q);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_status == BAD_SPAN |-> rsp_issued_mask == 0 && rsp_prefix_bytes == 0);
`endif
endmodule

// SPDX-License-Identifier: Apache-2.0

// Reclaim only the four owned AF4S staging ranges on a dedicated native
// guard client. The parent proves the old failure, authority and drained
// ownership before offering a command, and alone controls lease release.
module VX_dxa_v2_af4s_reclaim_writer #(
    parameter logic [24:0] IMAGE_FIRST_BEAT = '0,
    parameter logic [24:0] RAW_SCALE_BEAT = '0
) (
    input  wire         clk,
    input  wire         reset,

    input  wire         cmd_valid,
    output wire         cmd_ready,
    input  wire [31:0]  cmd_epoch,
    // A current or sticky fault from the owning scope, not a pause.
    input  wire         scope_fault,

    output wire         rsp_valid,
    input  wire         rsp_ready,
    output wire [31:0]  rsp_epoch,
    output wire [1:0]   rsp_status,
    output wire [3:0]   rsp_attempted_mask,
    output wire [3:0]   rsp_paid_mask,
    output wire [3:0]   rsp_corrected_mask,
    output wire         busy,
    output wire         quarantined,
    output wire         protocol_fault,
    output wire         guard_owed,

    output wire         guard_req_valid,
    input  wire         guard_req_ready,
    output wire [1:0]   guard_req_op,
    output wire [24:0]  guard_req_beat,
    output wire [7:0]   guard_req_tag,
    output wire [511:0] guard_req_data,
    output wire [63:0]  guard_req_strobe,
    input  wire         guard_rsp_valid,
    output wire         guard_rsp_ready,
    input  wire [1:0]   guard_rsp_op,
    input  wire [7:0]   guard_rsp_tag,
    input  wire         guard_rsp_error,
    input  wire         guard_rsp_corrected
);
    localparam [1:0] WRITE = 2'd1;
    localparam [1:0] OK = 2'd0, WRITE_ERROR = 2'd1, PROTOCOL = 2'd2;
    localparam [25:0] BEAT_LIMIT = 26'd1 << 25;
    localparam [25:0] IMAGE_BEAT_END = {1'b0, IMAGE_FIRST_BEAT} + 26'd3;
    localparam bit CONFIG_OK = IMAGE_BEAT_END <= BEAT_LIMIT
                          && (RAW_SCALE_BEAT < IMAGE_FIRST_BEAT || {1'b0, RAW_SCALE_BEAT} >= IMAGE_BEAT_END);
    if (!CONFIG_OK) begin : g_bad_config
        initial $fatal(1, "AF4S reclaim: overlapping or overflowing physical staging beats");
    end

    typedef enum logic [2:0] {IDLE, OFFER, WAIT_ACK, CHECK, REPORT, PARKED} state_t;
    state_t state_q;
    logic [31:0] epoch_q;
    logic [1:0] step_q, status_q;
    logic [7:0] tag_q;
    logic [3:0] attempted_q, paid_q, corrected_q;
    logic held_q, ack_error_q, fault_q;

    // The shared native guard cannot return this WRITE on its ingress
    // edge. Consume an unsolicited/contradictory echo for diagnosis but
    // leave the actual debt intact until a conforming return. No signal
    // that classifies a return depends on a prospective request fire.
    assign guard_owed = !reset && state_q == WAIT_ACK;
    assign guard_rsp_ready = !reset;
    wire rsp_echo = guard_rsp_valid && guard_rsp_ready;
    wire rsp_shape_ok = !(guard_rsp_corrected && (guard_rsp_error || !step_q[1]));
    wire match_echo = guard_owed && guard_rsp_op == WRITE && guard_rsp_tag == tag_q && rsp_shape_ok;
    wire guard_ack_fire = rsp_echo && match_echo;
    wire bad_echo = rsp_echo && !match_echo;
    wire fault_now = scope_fault || bad_echo;
    assign protocol_fault = !reset && (fault_q || fault_now);

    assign cmd_ready = !reset && CONFIG_OK && state_q == IDLE && cmd_epoch != 0 && !protocol_fault;
    wire cmd_fire = cmd_valid && cmd_ready;
    // A currently invalidated new offer may be suppressed. Once sampled
    // stalled, however, the old immutable request must still be accepted
    // and paid, even if no more zero writes may be admitted afterwards.
    assign guard_req_valid = !reset && state_q == OFFER && (held_q || !protocol_fault);
    wire guard_req_fire = guard_req_valid && guard_req_ready;
    assign guard_req_op = WRITE;
    assign guard_req_beat = step_q == 2'd3 ? RAW_SCALE_BEAT : IMAGE_FIRST_BEAT + 25'(step_q);
    assign guard_req_tag = tag_q;
    assign guard_req_data = '0;
    assign guard_req_strobe = !step_q[1] ? 64'hffffffffffffffff
                             : (step_q == 2'd2 ? 64'h00000000ffffffff : 64'h00000000000000ff);

    assign rsp_valid = !reset && state_q == REPORT;
    wire rsp_fire = rsp_valid && rsp_ready;
    assign rsp_epoch = epoch_q;
    assign rsp_status = status_q;
    assign rsp_attempted_mask = attempted_q;
    assign rsp_paid_mask = paid_q;
    assign rsp_corrected_mask = corrected_q;
    assign busy = !reset && state_q != IDLE;
    assign quarantined = !reset && (protocol_fault || state_q == PARKED
                                 || (state_q == CHECK && ack_error_q)
                                 || (state_q == REPORT && status_q != OK));

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            epoch_q <= '0;
            step_q <= '0;
            status_q <= OK;
            tag_q <= '0;
            attempted_q <= '0;
            paid_q <= '0;
            corrected_q <= '0;
            held_q <= 1'b0;
            ack_error_q <= 1'b0;
            fault_q <= 1'b0;
        end else begin
            if (fault_now)
                fault_q <= 1'b1;
            case (state_q)
                IDLE: if (fault_now) begin
                    state_q <= PARKED;
                end else if (cmd_fire) begin
                    epoch_q <= cmd_epoch;
                    step_q <= '0;
                    status_q <= OK;
                    attempted_q <= '0;
                    paid_q <= '0;
                    corrected_q <= '0;
                    ack_error_q <= 1'b0;
                    state_q <= OFFER;
                end
                OFFER: if (guard_req_fire) begin
                    attempted_q[step_q] <= 1'b1;
                    held_q <= 1'b0;
                    state_q <= WAIT_ACK;
                end else if (guard_req_valid) begin
                    held_q <= 1'b1;
                end else begin
                    status_q <= PROTOCOL;
                    state_q <= REPORT;
                end
                WAIT_ACK: if (guard_ack_fire) begin
                    ack_error_q <= guard_rsp_error;
                    if (!guard_rsp_error) begin
                        // Historical exact lower evidence, not permission
                        // to reuse. This may be a real drain after a fault.
                        paid_q[step_q] <= 1'b1;
                        corrected_q[step_q] <= guard_rsp_corrected;
                    end
                    tag_q <= tag_q + 8'd1;
                    state_q <= CHECK;
                end
                CHECK: begin
                    // Give a parent/guard diagnostic from the accepted
                    // return edge time to settle before any next result
                    // or offer. Fault wins over a matching write error.
                    if (protocol_fault) begin
                        status_q <= PROTOCOL;
                        state_q <= REPORT;
                    end else if (ack_error_q) begin
                        status_q <= WRITE_ERROR;
                        state_q <= REPORT;
                    end else if (step_q == 2'd3) begin
                        state_q <= REPORT;
                    end else begin
                        step_q <= step_q + 2'd1;
                        state_q <= OFFER;
                    end
                end
                // Do not retract or rewrite an already-offered result.
                // A later fault still prevents a new command and is
                // available to the parent as a separate sideband.
                REPORT: if (rsp_fire)
                    state_q <= status_q == OK && !protocol_fault ? IDLE : PARKED;
                PARKED: begin end
                default: begin
                    fault_q <= 1'b1;
                    state_q <= PARKED;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    function automatic logic prefix_mask(input logic [3:0] bits);
        return bits == 4'b0000 || bits == 4'b0001 || bits == 4'b0011
            || bits == 4'b0111 || bits == 4'b1111;
    endfunction

    assert property (@(posedge clk) disable iff (reset)
        protocol_fault |-> !cmd_ready && (!guard_req_valid || held_q));
    assert property (@(posedge clk) disable iff (reset)
        fault_now |=> protocol_fault);
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !guard_req_ready |=> guard_req_valid
            && $stable({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_fire |=> guard_owed && attempted_q[step_q] && $stable({tag_q, step_q}));
    assert property (@(posedge clk) disable iff (reset)
        guard_owed && !guard_ack_fire |=> guard_owed && $stable({tag_q, step_q, attempted_q, paid_q, corrected_q}));
    assert property (@(posedge clk) disable iff (reset)
        guard_ack_fire |-> guard_owed && attempted_q[step_q] && !paid_q[step_q]);
    assert property (@(posedge clk) disable iff (reset)
        prefix_mask(attempted_q) && prefix_mask(paid_q) && ((paid_q & ~attempted_q) == '0)
            && ((corrected_q & ~paid_q) == '0) && corrected_q[1:0] == '0);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid |-> !guard_owed && !guard_req_valid && (rsp_status != OK
            || (rsp_attempted_mask == 4'b1111 && rsp_paid_mask == 4'b1111)));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid
            && $stable({rsp_epoch, rsp_status, rsp_attempted_mask, rsp_paid_mask, rsp_corrected_mask}));
    assert property (@(posedge clk) disable iff (reset)
        state_q == PARKED |=> state_q == PARKED && !cmd_ready && !guard_req_valid);
`endif
endmodule

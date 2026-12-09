// SPDX-License-Identifier: Apache-2.0
//
// One bounded guarded two-slot batch; the integration connects stage_fire
// and completion_fire to the actual stock accepted transfers. This owner
// does not drive or backpressure those interfaces. It only permits the
// optional CTA0 read after both genuine host terminals have been paid.
module VX_dxa_v2_lmem64_compute_permit (
    input wire clk,
    input wire reset,

    input wire stage_fire,
    input wire [63:0] stage_ticket,
    input wire [31:0] stage_epoch,
    input wire [7:0] stage_tag,
    // Derived by the integration from the actual staged descriptor fields:
    // plain, contiguous, in-range rank one, 8-bit, unswizzled 64-byte A.
    input wire stage_a_plain64,

    input wire completion_fire,
    input wire [63:0] completion_ticket,
    input wire [31:0] completion_epoch,
    input wire [7:0] completion_tag,
    input wire completion_success,
    input wire [1:0] completion_b0,
    input wire [1:0] completion_b1,
    input wire completion_child,
    input wire [2:0] completion_ctas,
    input wire [2:0] completion_notified,
    input wire [1:0] completion_outcome,
    input wire [3:0] completion_status,
    input wire [13:0] completion_a_bytes,
    input wire [13:0] completion_b_bytes,
    input wire [13:0] completion_c_bytes,
    input wire completion_lease_fault,

    output wire snapshot_valid,
    input wire snapshot_ready,
    output wire [63:0] snapshot_ticket,
    output wire [31:0] snapshot_epoch,
    output wire [7:0] snapshot_tag,
    output wire ineligible,
    output wire protocol_fault
);
    typedef struct packed {
        logic [31:0] epoch;
        logic [7:0] tag;
    } identity_t;

    localparam logic [63:0] TICKET_A = 64'd64;
    localparam logic [63:0] TICKET_B = 64'd128;
    localparam logic [2:0] SELECTED_CTAS = 3'b101;

    typedef enum logic [1:0] { COLLECT, OFFER, DONE, CLOSED } phase_t;
    phase_t phase_q;
    identity_t a_q, b_q;
    logic a_staged_q, b_staged_q, a_shape_q, a_paid_q;
    logic protocol_fault_q;

    function automatic bit known(input logic bit_value);
        return (bit_value === 1'b0) || (bit_value === 1'b1);
    endfunction

    wire live = reset === 1'b0;
    wire stage_a = stage_ticket === TICKET_A;
    wire stage_b = stage_ticket === TICKET_B;
    wire stage_known = known(^{stage_epoch, stage_tag, stage_a_plain64});

    // A terminal pays an earlier staged identity, not a same-edge offer.
    wire terminal_a = a_staged_q && b_staged_q && !a_paid_q && completion_ticket === TICKET_A
        && completion_epoch === a_q.epoch && completion_tag === a_q.tag;
    wire terminal_b = b_staged_q && a_paid_q && completion_ticket === TICKET_B
        && completion_epoch === b_q.epoch && completion_tag === b_q.tag;
    wire terminal_fields_known = known(^{completion_success, completion_b0, completion_b1,
        completion_child, completion_ctas, completion_notified, completion_outcome,
        completion_status, completion_a_bytes, completion_b_bytes, completion_c_bytes,
        completion_lease_fault});
    wire terminal_clean = terminal_fields_known && completion_success
        && completion_b0 == 2'd0 && completion_b1 == 2'd0 && completion_child
        && completion_ctas == SELECTED_CTAS && completion_notified == SELECTED_CTAS
        && completion_outcome == 2'd0 && completion_status == 4'd0 && !completion_lease_fault;
    wire terminal_a64 = terminal_clean && completion_a_bytes == 14'd64
        && completion_b_bytes == 14'd0 && completion_c_bytes == 14'd64;

    assign snapshot_valid = live && phase_q == OFFER;
    assign snapshot_ticket = snapshot_valid ? TICKET_A : '0;
    assign snapshot_epoch = snapshot_valid ? a_q.epoch : '0;
    assign snapshot_tag = snapshot_valid ? a_q.tag : '0;
    assign ineligible = live && phase_q == CLOSED;
    assign protocol_fault = live && protocol_fault_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            phase_q <= COLLECT;
            a_q <= '0;
            b_q <= '0;
            a_staged_q <= 1'b0;
            b_staged_q <= 1'b0;
            a_shape_q <= 1'b0;
            a_paid_q <= 1'b0;
            protocol_fault_q <= 1'b0;
        end else begin
            case (phase_q)
                COLLECT: begin
                    if (stage_fire !== 1'b0) begin
                        if (stage_fire !== 1'b1 || !stage_known) begin
                            phase_q <= CLOSED;
                            protocol_fault_q <= 1'b1;
                        end else if (stage_a && !a_staged_q && !b_staged_q) begin
                            a_q <= '{epoch: stage_epoch, tag: stage_tag};
                            a_staged_q <= 1'b1;
                            a_shape_q <= stage_a_plain64;
                        end else if (stage_b && a_staged_q && !b_staged_q) begin
                            b_q <= '{epoch: stage_epoch, tag: stage_tag};
                            b_staged_q <= 1'b1;
                        end else begin
                            phase_q <= CLOSED;
                            protocol_fault_q <= 1'b1;
                        end
                    end
                    if (completion_fire !== 1'b0) begin
                        // The bounded profile stages both slots before any
                        // doorbell; stage/terminal overlap is not legal here.
                        if (completion_fire !== 1'b1 || stage_fire !== 1'b0
                         || !terminal_fields_known || (!terminal_a && !terminal_b)) begin
                            phase_q <= CLOSED;
                            protocol_fault_q <= 1'b1;
                        end else if (terminal_a) begin
                            if (!a_shape_q || !terminal_a64)
                                phase_q <= CLOSED;
                            else
                                a_paid_q <= 1'b1;
                        end else begin
                            phase_q <= terminal_clean ? OFFER : CLOSED;
                        end
                    end
                end
                OFFER: begin
                    // Once visible, the lease must remain stable even if a
                    // later impossible original event is diagnosed.
                    if (stage_fire !== 1'b0 || completion_fire !== 1'b0)
                        protocol_fault_q <= 1'b1;
                    if (snapshot_ready === 1'b1)
                        phase_q <= DONE;
                end
                DONE: begin
                    if (stage_fire !== 1'b0 || completion_fire !== 1'b0)
                        protocol_fault_q <= 1'b1;
                end
                CLOSED: begin
                    // Original stock work may still drain. No new lease.
                end
                default: begin
                    phase_q <= CLOSED;
                    protocol_fault_q <= 1'b1;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        snapshot_valid && snapshot_ready !== 1'b1 |=> snapshot_valid &&
        $stable({snapshot_ticket, snapshot_epoch, snapshot_tag}));
    assert property (@(posedge clk) disable iff (reset)
        snapshot_valid |-> a_staged_q && b_staged_q && a_shape_q && a_paid_q);
    assert property (@(posedge clk) disable iff (reset) ineligible |-> !snapshot_valid);
`endif
endmodule

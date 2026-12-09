// SPDX-License-Identifier: Apache-2.0

// Bind one consuming job to the paid stock boot receipt for the fixed
// source aperture. This gate is for the existing frame-feed ingress,
// whose READY is independent of VALID. It pairs the two actual takes;
// it does not create a lower offer that needs to survive a later fault.
module VX_dxa_v2_guarded_cold_import_gate (
    input  wire clk, reset,
    input  wire source_open, source_protocol_fault,
    input  wire boot_rsp_valid, boot_rsp_ready,
    input  wire [31:0] boot_rsp_id,
    input  wire [3:0] boot_rsp_status,
    input  wire [7:0] boot_rsp_committed_beats, boot_rsp_verified_beats,
    input  wire boot_rsp_fault_addr_valid,

    input  wire import_valid,
    output wire import_ready,
    input  wire [7:0] import_tag,
    input  wire [31:0] import_epoch, import_bytes,
    input  wire [47:0] import_base,

    output wire job_valid,
    input  wire job_ready,
    output wire [7:0] job_tag,
    output wire [31:0] job_epoch, job_bytes, job_window_base, job_window_end,
    output wire [47:0] job_base,
    output wire identity_fault
);
    localparam logic [31:0] APERTURE_BASE=32'h240, APERTURE_END=32'h300;
    logic boot_terminal_q, boot_good_q, submitted_q, fault_q;
    logic [31:0] boot_id_q;

    function automatic bit known(input logic bit_value);
        return (bit_value === 1'b0) || (bit_value === 1'b1);
    endfunction

    wire live = reset === 1'b0;
    wire boot_pay = (boot_rsp_valid === 1'b1) && (boot_rsp_ready === 1'b1);
    wire boot_flags_known = known(^{boot_rsp_id,boot_rsp_status,
        boot_rsp_committed_beats,boot_rsp_verified_beats,boot_rsp_fault_addr_valid});
    wire boot_match = boot_flags_known && (boot_rsp_id != 0) &&
        (boot_rsp_status === 4'd0) && (boot_rsp_committed_beats === 8'd3) &&
        (boot_rsp_verified_beats === 8'd3) && (boot_rsp_fault_addr_valid === 1'b0);
    wire typed_failure = boot_flags_known && (boot_rsp_id != 0) &&
        (boot_rsp_status >= 4'd1) && (boot_rsp_status <= 4'd7) &&
        (boot_rsp_verified_beats <= boot_rsp_committed_beats) && (boot_rsp_committed_beats <= 8'd3);
    wire boot_malformed = boot_pay && (boot_terminal_q || !(boot_match || typed_failure));
    wire boot_evidence = (source_open === 1'b1) && (source_protocol_fault === 1'b0)
        && boot_terminal_q && boot_good_q;

    wire [48:0] import_end = {1'b0,import_base} + {17'd0,import_bytes};
    wire request_match = known(^{import_tag,import_epoch,import_base,import_bytes})
        && (import_epoch === boot_id_q) && (import_bytes != 0)
        && ({1'b0,import_base} >= {17'd0,APERTURE_BASE})
        && (import_end <= {17'd0,APERTURE_END});
    wire invalid_job = boot_evidence && !submitted_q && (import_valid !== 1'b0)
        && ((import_valid !== 1'b1) || !request_match);
    wire inconsistent_source = (source_open === 1'b1) && !(boot_terminal_q && boot_good_q);
    wire fault_now = boot_malformed || invalid_job || inconsistent_source
        || (source_protocol_fault !== 1'b0);

    assign import_ready = live && boot_evidence && !submitted_q
        && !fault_q && !fault_now && request_match && (job_ready === 1'b1);
    wire job_take = import_ready && (import_valid === 1'b1);
    assign job_valid = job_take;
    // READY may examine these original metadata fields. Only the
    // paired VALID is gated; masking data by READY could create a loop.
    assign job_tag = import_tag;
    assign job_epoch = import_epoch;
    assign job_base = import_base;
    assign job_bytes = import_bytes;
    assign job_window_base = APERTURE_BASE;
    assign job_window_end = APERTURE_END;
    assign identity_fault = live && (fault_q || fault_now);

    always_ff @(posedge clk) begin
        if (reset === 1'b1) begin
            boot_terminal_q <= 1'b0;
            boot_good_q <= 1'b0;
            submitted_q <= 1'b0;
            boot_id_q <= '0;
            fault_q <= 1'b0;
        end else if (live) begin
            if (boot_pay && !boot_terminal_q) begin
                boot_terminal_q <= 1'b1;
                if (boot_match && !fault_q && !fault_now) begin
                    boot_good_q <= 1'b1;
                    boot_id_q <= boot_rsp_id;
                end
            end
            if (job_take)
                submitted_q <= 1'b1;
            if (fault_now)
                fault_q <= 1'b1;
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        job_valid |-> (job_ready === 1'b1) && boot_evidence && request_match
            && !identity_fault && (job_window_base === APERTURE_BASE)
            && (job_window_end === APERTURE_END));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        job_valid |=> !job_valid);
`endif
endmodule

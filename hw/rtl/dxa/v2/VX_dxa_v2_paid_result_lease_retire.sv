// SPDX-License-Identifier: Apache-2.0
// Observe an exclusive cold job's real accepted identities before paying
// its stock memory retirement. The binder must prohibit new uses of that
// job after its already drained, authorized lower release is exposed.
module VX_dxa_v2_paid_result_lease_retire #(
    parameter int DESC_BITS = 8
) (
    input  wire clk, reset, independent_fault, backend_quiet,
    output wire setup_scope_open,
    input  wire setup_take,
    input  wire [31:0] setup_id,
    input  wire [1:0] setup_status, setup_stock_seen,
    input  wire import_take,
    input  wire [31:0] import_epoch,
    input  wire compute_take,
    input  wire [31:0] compute_epoch,
    input  wire [DESC_BITS-1:0] compute_desc,
    input  wire result_take,
    input  wire [31:0] result_epoch,
    input  wire [DESC_BITS-1:0] result_desc,

    output wire lower_valid,
    input  wire lower_ready,
    output wire [31:0] lower_id, lower_epoch,
    output wire lower_drained,
    input  wire lower_rsp_valid,
    output wire lower_rsp_ready,
    input  wire [31:0] lower_rsp_id,
    input  wire [1:0] lower_rsp_status, lower_rsp_stock_seen,

    output wire rsp_valid,
    input  wire rsp_ready,
    output wire [31:0] rsp_id, rsp_epoch,
    output wire [DESC_BITS-1:0] rsp_desc,
    output wire [1:0] rsp_status, rsp_stock_seen,
    output wire protocol_fault
);
    localparam logic [1:0] CLEAN=2'd0, FAILED=2'd3;
    typedef enum logic [3:0] {WAIT_SETUP, WAIT_IMPORT, WAIT_COMPUTE, WAIT_RESULT,
        OFFER_CLOSE, WAIT_CLOSE, HOLD_CLOSE, DONE, PARK} phase_t;
    phase_t phase_q;
    logic [31:0] id_q, epoch_q;
    logic [DESC_BITS-1:0] desc_q;
    logic fault_q, lower_held_q;
    logic [1:0] status_q, seen_q;

    function automatic bit known(input logic reduced_value);
        return (reduced_value === 1'b0) || (reduced_value === 1'b1);
    endfunction

    wire live = reset === 1'b0;
    wire good_setup = phase_q == WAIT_SETUP && (setup_take === 1'b1) &&
                      known(^{setup_id,setup_status,setup_stock_seen}) && setup_id != 0 &&
                      (setup_status != CLEAN || setup_stock_seen == 2'b11);
    wire good_import = phase_q == WAIT_IMPORT && (import_take === 1'b1) &&
                       known(^import_epoch) && import_epoch != 0;
    wire good_compute = phase_q == WAIT_COMPUTE && (compute_take === 1'b1) &&
                        compute_epoch === epoch_q && known(^compute_desc);
    wire good_result = phase_q == WAIT_RESULT && (result_take === 1'b1) &&
                       result_epoch === epoch_q && result_desc === desc_q;
    wire foreign_event = (setup_take !== 1'b0 && !good_setup) ||
                         (import_take !== 1'b0 && !good_import) ||
                         (compute_take !== 1'b0 && !good_compute) ||
                         (result_take !== 1'b0 && !good_result);
    wire own_lower_head = phase_q == WAIT_CLOSE && (lower_rsp_valid === 1'b1) &&
                          (lower_rsp_id === id_q) && known(^{lower_rsp_status,lower_rsp_stock_seen}) &&
                          ((lower_rsp_status == CLEAN && lower_rsp_stock_seen == 2'b11) ||
                           (lower_rsp_status == FAILED && lower_rsp_stock_seen != 2'b10));
    wire foreign_lower = lower_rsp_valid !== 1'b0 && !own_lower_head;
    wire fault_now = live && (foreign_event || foreign_lower || (independent_fault !== 1'b0));
    wire closed_authority = (backend_quiet === 1'b1) && !fault_q && !fault_now;
    assign protocol_fault = live && (fault_q || fault_now);
    assign setup_scope_open = live && phase_q == WAIT_SETUP && !fault_q;
    assign lower_valid = live && phase_q == OFFER_CLOSE && (lower_held_q || closed_authority);
    assign lower_id = lower_valid ? id_q : '0;
    assign lower_epoch = live && (phase_q == OFFER_CLOSE || phase_q == WAIT_CLOSE) ? epoch_q : '0;
    assign lower_drained = lower_valid;
    wire lower_take = lower_valid && (lower_ready === 1'b1);
    assign lower_rsp_ready = live && own_lower_head;
    wire lower_pay = lower_rsp_ready && (lower_rsp_valid === 1'b1);
    assign rsp_valid = live && phase_q == HOLD_CLOSE;
    assign {rsp_id,rsp_epoch,rsp_desc,rsp_status,rsp_stock_seen} =
           rsp_valid ? {id_q,epoch_q,desc_q,status_q,seen_q} : '0;
    wire pay = rsp_valid && (rsp_ready === 1'b1);

    always_ff @(posedge clk) begin
        if (reset) begin
            phase_q <= WAIT_SETUP;
            {id_q,epoch_q,desc_q,fault_q,lower_held_q,status_q,seen_q} <= '0;
        end else if (live) begin
            if (fault_now)
                fault_q <= 1'b1;
            lower_held_q <= lower_valid && !lower_take;
            case(phase_q)
                WAIT_SETUP: if (fault_q || fault_now) phase_q <= PARK;
                            else if (good_setup) begin
                                id_q <= setup_id;
                                phase_q <= setup_status == CLEAN ? WAIT_IMPORT : DONE;
                            end
                WAIT_IMPORT: if (fault_q || fault_now) phase_q <= PARK;
                             else if (good_import) begin epoch_q <= import_epoch; phase_q <= WAIT_COMPUTE; end
                WAIT_COMPUTE: if (fault_q || fault_now) phase_q <= PARK;
                              else if (good_compute) begin desc_q <= compute_desc; phase_q <= WAIT_RESULT; end
                WAIT_RESULT: if (fault_q || fault_now) phase_q <= PARK;
                             else if (good_result) phase_q <= OFFER_CLOSE;
                OFFER_CLOSE: if (lower_take) phase_q <= WAIT_CLOSE;
                             else if (!lower_held_q && (fault_q || fault_now)) begin
                                 status_q <= FAILED;
                                 phase_q <= HOLD_CLOSE;
                             end
                WAIT_CLOSE: if (lower_pay) begin
                                seen_q <= lower_rsp_stock_seen;
                                status_q <= (fault_q || fault_now) ? FAILED : lower_rsp_status;
                                phase_q <= HOLD_CLOSE;
                            end
                HOLD_CLOSE: if (pay) phase_q <= DONE;
                DONE, PARK: begin end
                default: begin phase_q <= PARK; fault_q <= 1'b1; end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        lower_valid && !lower_take |=> lower_valid && $stable({lower_id,lower_epoch,lower_drained}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        rsp_valid && !pay |=> rsp_valid && $stable({rsp_id,rsp_epoch,rsp_desc,rsp_status,rsp_stock_seen}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        rsp_valid && rsp_status == CLEAN |-> rsp_stock_seen == 2'b11);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        lower_take |=> !lower_valid);
`endif
endmodule

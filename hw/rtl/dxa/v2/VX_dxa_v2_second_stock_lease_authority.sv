// SPDX-License-Identifier: Apache-2.0

// Scope one further stock allocation to an actual paid second boot. The
// existing stock allocator remains the sole issuer of ALLOC and QUERY.
module VX_dxa_v2_second_stock_lease_authority (
    input wire clk,
    input wire reset,
    input wire independent_fault,
    input wire first_close_paid,
    input wire [31:0] first_close_id,
    input wire second_boot_paid,
    input wire [31:0] second_boot_id,

    input wire prepare_valid,
    input wire [31:0] prepare_id,
    output wire prepare_ready,
    output wire stock_prepare_valid,
    input wire stock_prepare_ready,
    input wire stock_allocation_live,

    input wire stock_prepare_rsp_paid,
    input wire [31:0] stock_prepare_rsp_id,
    input wire [1:0] stock_prepare_rsp_status, stock_prepare_rsp_seen,

    output wire second_lease_confirmed,
    output wire [31:0] confirmed_prepare_id, confirmed_boot_id,
    output wire protocol_fault
);
    localparam logic [1:0] OK=2'd0;
    typedef enum logic [2:0] { OLD_CLOSE, NEW_BOOT, ARM, WAIT_STOCK, VERIFY_STOCK, CONFIRMED, PARK } phase_t;
    phase_t phase_q;
    logic fault_q;
    logic [31:0] old_id_q, new_id_q, boot_id_q;

    function automatic bit known_nonzero(input logic [31:0] id);
        return ((^id) !== 1'bx) && (id != 0);
    endfunction

    wire old_close = (first_close_paid === 1'b1) && phase_q == OLD_CLOSE
        && known_nonzero(first_close_id) && (stock_allocation_live === 1'b0);
    wire new_boot = (second_boot_paid === 1'b1) && phase_q == NEW_BOOT
        && known_nonzero(second_boot_id) && (stock_allocation_live === 1'b0);
    wire good_stock = (stock_prepare_rsp_paid === 1'b1) && phase_q == WAIT_STOCK
        && (stock_prepare_rsp_id === new_id_q) && (stock_prepare_rsp_status === OK)
        && (stock_prepare_rsp_seen === 2'b11) && (stock_allocation_live === 1'b0);
    wire live = reset === 1'b0;
    wire fault_now = live && ((independent_fault !== 1'b0)
        || ((first_close_paid !== 1'b0) && !old_close)
        || ((second_boot_paid !== 1'b0) && !new_boot)
        || ((stock_prepare_rsp_paid !== 1'b0) && !good_stock));
    wire eligible = live && !fault_q && !fault_now && phase_q == ARM
        && (stock_allocation_live === 1'b0) && known_nonzero(prepare_id) && (prepare_id > old_id_q);
    assign prepare_ready = eligible && (stock_prepare_ready === 1'b1);
    assign stock_prepare_valid = eligible && (prepare_valid === 1'b1);
    wire taken = stock_prepare_valid && prepare_ready;
    assign second_lease_confirmed = live && !fault_q && !fault_now && phase_q == CONFIRMED
        && (stock_allocation_live === 1'b1);
    assign confirmed_prepare_id = second_lease_confirmed ? new_id_q : '0;
    assign confirmed_boot_id = second_lease_confirmed ? boot_id_q : '0;
    // The originating handshakes may depend on the outer diagnostic OR.
    // Do not report their same-edge checking back through that path.
    assign protocol_fault = live && fault_q;

    always_ff @(posedge clk) begin
        if (reset === 1'b1) begin
            phase_q <= OLD_CLOSE;
            {old_id_q,new_id_q,boot_id_q,fault_q} <= '0;
        end else if (live) begin
            if (fault_now || fault_q) begin
                phase_q <= PARK;
                fault_q <= 1'b1;
            end else begin
                case (phase_q)
                    OLD_CLOSE: if (old_close) begin old_id_q <= first_close_id; phase_q <= NEW_BOOT; end
                    NEW_BOOT: if (new_boot) begin boot_id_q <= second_boot_id; phase_q <= ARM; end
                    ARM: if (taken) begin new_id_q <= prepare_id; phase_q <= WAIT_STOCK; end
                    WAIT_STOCK: if (good_stock) phase_q <= VERIFY_STOCK;
                    VERIFY_STOCK: begin
                        if (stock_allocation_live === 1'b1)
                            phase_q <= CONFIRMED;
                        else begin
                            phase_q <= PARK;
                            fault_q <= 1'b1;
                        end
                    end
                    CONFIRMED, PARK: begin end
                    default: begin phase_q <= PARK; fault_q <= 1'b1; end
                endcase
            end
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        taken |-> !stock_allocation_live && prepare_id>old_id_q);
    assert property (@(posedge clk) disable iff (reset)
        second_lease_confirmed |-> !prepare_ready && !stock_prepare_valid);
    assert property (@(posedge clk) disable iff (reset)
        $rose(second_lease_confirmed) |-> $past(phase_q == VERIFY_STOCK && stock_allocation_live));
`endif
endmodule

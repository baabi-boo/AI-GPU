// SPDX-License-Identifier: Apache-2.0

// Formats one CTA-local element as a bank-row write. A fabric may queue the
// row, so the engine's response waits for a separate destination commit.
module VX_dxa_v2_lmem_store #(
    parameter integer LMEM_ADDR_WIDTH = 18,
    parameter integer NUM_CTA         = 8,
    parameter integer ROW_BYTES       = 32,
    localparam integer CTA_WIDTH      = (NUM_CTA > 1) ? $clog2(NUM_CTA) : 1,
    localparam integer OFFSET_WIDTH   = $clog2(ROW_BYTES),
    localparam integer ROW_ADDR_WIDTH = LMEM_ADDR_WIDTH - OFFSET_WIDTH
) (
    input  logic                       clk,
    input  logic                       reset,
    input  logic                       dxa_req_valid,
    output logic                       dxa_req_ready,
    input  logic [CTA_WIDTH-1:0]       dxa_req_cta,
    input  logic [LMEM_ADDR_WIDTH-1:0] dxa_req_addr,
    input  logic [1:0]                 dxa_req_size,
    input  logic [63:0]                dxa_req_data,
    output logic                       dxa_rsp_valid,
    input  logic                       dxa_rsp_ready,
    output logic                       dxa_rsp_error,

    output logic                       cta_req_valid,
    input  logic                       cta_req_ready,
    output logic [CTA_WIDTH-1:0]       cta_req_id,
    output logic [ROW_ADDR_WIDTH-1:0]  cta_req_row,
    output logic [ROW_BYTES-1:0]       cta_req_strb,
    output logic [ROW_BYTES*8-1:0]     cta_req_data,
    input  logic                       cta_commit_valid,
    output logic                       cta_commit_ready,
    input  logic [CTA_WIDTH-1:0]       cta_commit_id,
    input  logic                       cta_commit_error
);
    typedef enum logic [1:0] {IDLE, SEND, WAIT_COMMIT, RETIRE} state_e;
    state_e state_r;
    logic [CTA_WIDTH-1:0] cta_r;
    logic [ROW_ADDR_WIDTH-1:0] row_r;
    logic [OFFSET_WIDTH-1:0] offset_r;
    logic [1:0] size_r;
    logic [63:0] payload_r;
    logic error_r;

`ifndef SYNTHESIS
    initial begin
        if (ROW_BYTES < 8 || (ROW_BYTES & (ROW_BYTES - 1)) != 0 ||
            LMEM_ADDR_WIDTH <= OFFSET_WIDTH || NUM_CTA < 1) begin
            $fatal(1, "VX_dxa_v2_lmem_store: unsupported bank row, LMEM, or CTA width");
        end
    end
`endif

    logic [7:0] lane_mask_w;
    logic [63:0] masked_data_w;
    logic [3:0] req_bytes_w;
    logic bad_req_w;

    always_comb begin
        case (size_r)
            2'd0: begin lane_mask_w = 8'h01; end
            2'd1: begin lane_mask_w = 8'h03; end
            2'd2: begin lane_mask_w = 8'h0f; end
            default: begin lane_mask_w = 8'hff; end
        endcase
        for (integer lane = 0; lane < 8; ++lane) begin
            masked_data_w[lane*8 +: 8] = lane_mask_w[lane] ? payload_r[lane*8 +: 8] : '0;
        end
    end

    assign req_bytes_w = 4'd1 << dxa_req_size;
    assign bad_req_w = (int'(dxa_req_cta) >= NUM_CTA) ||
        ((dxa_req_addr & LMEM_ADDR_WIDTH'(req_bytes_w - 4'd1)) != '0);

    assign dxa_req_ready    = !reset && (state_r == IDLE);
    assign dxa_rsp_valid    = !reset && (state_r == RETIRE);
    assign dxa_rsp_error    = error_r;
    assign cta_req_valid    = !reset && (state_r == SEND);
    assign cta_req_id       = cta_r;
    assign cta_req_row      = row_r;
    assign cta_req_strb     = ROW_BYTES'(lane_mask_w) << offset_r;
    assign cta_req_data     = (ROW_BYTES*8)'(masked_data_w) << {offset_r, 3'b0};
    assign cta_commit_ready = !reset && (state_r == WAIT_COMMIT);

    always_ff @(posedge clk) begin
        if (reset) begin
            state_r   <= IDLE;
            cta_r     <= '0;
            row_r     <= '0;
            offset_r  <= '0;
            size_r    <= '0;
            payload_r <= '0;
            error_r   <= 1'b0;
        end else begin
            case (state_r)
                IDLE: begin
                    if (dxa_req_valid) begin
                        cta_r     <= dxa_req_cta;
                        row_r     <= dxa_req_addr[LMEM_ADDR_WIDTH-1:OFFSET_WIDTH];
                        offset_r  <= dxa_req_addr[OFFSET_WIDTH-1:0];
                        size_r    <= dxa_req_size;
                        payload_r <= dxa_req_data;
                        error_r   <= bad_req_w;
                        state_r   <= bad_req_w ? RETIRE : SEND;
                    end
                end
                SEND: begin
                    if (cta_req_ready) begin
                        state_r <= WAIT_COMMIT;
                    end
                end
                WAIT_COMMIT: begin
                    if (cta_commit_valid) begin
                        error_r <= cta_commit_error || (cta_commit_id != cta_r);
                        state_r <= RETIRE;
                    end
                end
                RETIRE: begin
                    if (dxa_rsp_ready) begin
                        state_r <= IDLE;
                    end
                end
                default: begin
                    state_r <= IDLE;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        cta_req_valid && !cta_req_ready |=>
            cta_req_valid && $stable({cta_req_id, cta_req_row, cta_req_strb, cta_req_data}));
    assert property (@(posedge clk) disable iff (reset)
        dxa_rsp_valid && !dxa_rsp_ready |=> dxa_rsp_valid && $stable(dxa_rsp_error));
`endif
endmodule

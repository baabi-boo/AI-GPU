// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Direct endpoint only: each DMA interface must terminate at one stock
// VX_lmem_unit with DMA enabled. Its write handshake is the bank write edge.
module VX_dxa_v2_cta_lmem_bridge #(
    parameter int NUM_CTA = 8,
    parameter int LMEM_ADDR_WIDTH = 18,
    parameter int ROW_BYTES = 32,
    parameter int ENDPOINT_ROWS = 128,
    localparam int CTA_WIDTH = (NUM_CTA > 1) ? $clog2(NUM_CTA) : 1,
    localparam int ROW_ADDR_WIDTH = LMEM_ADDR_WIDTH - $clog2(ROW_BYTES)
) (
    input wire clk,
    input wire reset,

    input wire cta_req_valid,
    output wire cta_req_ready,
    input wire [CTA_WIDTH-1:0] cta_req_id,
    input wire [ROW_ADDR_WIDTH-1:0] cta_req_row,
    input wire [ROW_BYTES-1:0] cta_req_strb,
    input wire [ROW_BYTES*8-1:0] cta_req_data,

    output wire cta_commit_valid,
    input wire cta_commit_ready,
    output wire [CTA_WIDTH-1:0] cta_commit_id,
    output wire cta_commit_error,
    VX_mem_bus_if.master dma_bus_if [NUM_CTA]
);
    localparam int DMA_ROW_WIDTH = (ENDPOINT_ROWS > 1) ? $clog2(ENDPOINT_ROWS) : 1;
    typedef enum logic [1:0] {IDLE, BANK_WRITE, COMMIT} state_t;
    state_t state_r;
    logic [CTA_WIDTH-1:0] id_r;
    logic [DMA_ROW_WIDTH-1:0] row_r;
    logic [ROW_BYTES-1:0] strb_r;
    logic [ROW_BYTES*8-1:0] data_r;
    logic error_r;

    // Compare the original request width, including high rows which would
    // alias legal rows if narrowed first. Nothing is issued for a rejection.
    wire reject = {1'b0, cta_req_id} >= (CTA_WIDTH+1)'(NUM_CTA)
               || {1'b0, cta_req_row} >= (ROW_ADDR_WIDTH+1)'(ENDPOINT_ROWS)
               || cta_req_strb == '0;
    wire [NUM_CTA-1:0] bank_fire;

    assign cta_req_ready = !reset && state_r == IDLE;
    assign cta_commit_valid = !reset && state_r == COMMIT;
    assign cta_commit_id = id_r;
    assign cta_commit_error = error_r;

`ifndef SYNTHESIS
    initial begin
        if (NUM_CTA < 1 || ROW_BYTES < 8 || (ROW_BYTES & (ROW_BYTES - 1)) != 0 ||
            ROW_ADDR_WIDTH < 1 || ROW_ADDR_WIDTH > 30 ||
            ENDPOINT_ROWS < 2 || ENDPOINT_ROWS > (1 << ROW_ADDR_WIDTH))
            $fatal(1, "VX_dxa_v2_cta_lmem_bridge: incompatible CTA or row geometry");
    end
`endif

    for (genvar i = 0; i < NUM_CTA; ++i) begin : g_endpoint
        assign dma_bus_if[i].req_valid = !reset && state_r == BANK_WRITE && id_r == CTA_WIDTH'(i);
        assign dma_bus_if[i].req_data.rw = 1'b1;
        assign dma_bus_if[i].req_data.addr = row_r;
        assign dma_bus_if[i].req_data.data = data_r;
        assign dma_bus_if[i].req_data.byteen = strb_r;
        assign dma_bus_if[i].req_data.attr = '0;
        assign dma_bus_if[i].req_data.tag = '0;
        assign dma_bus_if[i].rsp_ready = 1'b0;
        assign bank_fire[i] = dma_bus_if[i].req_valid && dma_bus_if[i].req_ready;
        `UNUSED_VAR (dma_bus_if[i].rsp_data)
`ifndef SYNTHESIS
        initial begin
            if ($bits(dma_bus_if[i].req_data.addr) != DMA_ROW_WIDTH ||
                $bits(dma_bus_if[i].req_data.byteen) != ROW_BYTES)
                $fatal(1, "VX_dxa_v2_cta_lmem_bridge: DMA port does not match endpoint geometry");
        end
`endif
`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset)
            dma_bus_if[i].req_valid && !dma_bus_if[i].req_ready |=>
                dma_bus_if[i].req_valid && $stable(dma_bus_if[i].req_data));
        assert property (@(posedge clk) disable iff (reset) !dma_bus_if[i].rsp_valid);
`else
        `UNUSED_VAR (dma_bus_if[i].rsp_valid)
`endif
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state_r <= IDLE;
            id_r <= '0;
            row_r <= '0;
            strb_r <= '0;
            data_r <= '0;
            error_r <= 1'b0;
        end else begin
            case (state_r)
                IDLE: if (cta_req_valid) begin
                    id_r <= cta_req_id;
                    error_r <= reject;
                    if (reject) begin
                        state_r <= COMMIT;
                    end else begin
                        row_r <= DMA_ROW_WIDTH'(cta_req_row);
                        strb_r <= cta_req_strb;
                        data_r <= cta_req_data;
                        state_r <= BANK_WRITE;
                    end
                end
                BANK_WRITE: if (|bank_fire)
                    state_r <= COMMIT;
                COMMIT: if (cta_commit_ready)
                    state_r <= IDLE;
                default: state_r <= IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset) $onehot0(bank_fire));
    assert property (@(posedge clk) disable iff (reset)
        cta_commit_valid && !cta_commit_ready |=>
            cta_commit_valid && $stable({cta_commit_id, cta_commit_error}));
    assert property (@(posedge clk) disable iff (reset)
        cta_commit_valid && !cta_commit_error && $rose(cta_commit_valid) |-> $past(|bank_fire));
    assert property (@(posedge clk) disable iff (reset)
        cta_req_valid && cta_req_ready && reject |=>
            cta_commit_valid && cta_commit_error && cta_commit_id == $past(cta_req_id));
`endif
endmodule

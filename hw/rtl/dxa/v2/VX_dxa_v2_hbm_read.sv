// SPDX-License-Identifier: Apache-2.0

// Little-endian DXA byte reads over the full-beat native HBM host port.
module VX_dxa_v2_hbm_read #(
    parameter integer ADDR_WIDTH      = 48,
    parameter integer HBM_ADDR_WIDTH  = 25,
    parameter integer HBM_DATA_BITS   = 512,
    parameter integer HBM_TAG_WIDTH   = 8,
    parameter logic [HBM_TAG_WIDTH-1:0] READ_TAG = HBM_TAG_WIDTH'(8'hd0),
    localparam integer BEAT_BYTES     = HBM_DATA_BITS / 8,
    localparam integer BYTE_BITS      = $clog2(BEAT_BYTES),
    localparam integer NATIVE_BITS    = HBM_ADDR_WIDTH + BYTE_BITS,
    localparam integer EFFECTIVE_BITS = (NATIVE_BITS < ADDR_WIDTH) ? NATIVE_BITS : ADDR_WIDTH
) (
    input  logic                      clk,
    input  logic                      reset,
    input  logic                      dxa_req_valid,
    output logic                      dxa_req_ready,
    input  logic [ADDR_WIDTH-1:0]     dxa_req_addr,
    input  logic [1:0]                dxa_req_size,
    output logic                      dxa_rsp_valid,
    input  logic                      dxa_rsp_ready,
    output logic [63:0]               dxa_rsp_data,
    output logic                      dxa_rsp_corrected,
    output logic                      dxa_rsp_error,

    output logic                      hbm_req_valid,
    input  logic                      hbm_req_ready,
    output logic [HBM_ADDR_WIDTH-1:0] hbm_req_addr,
    output logic [HBM_TAG_WIDTH-1:0]  hbm_req_tag,
    input  logic                      hbm_rsp_valid,
    output logic                      hbm_rsp_ready,
    input  logic                      hbm_rsp_write,
    input  logic [HBM_TAG_WIDTH-1:0]  hbm_rsp_tag,
    input  logic [HBM_DATA_BITS-1:0]  hbm_rsp_data,
    input  logic                      hbm_rsp_corrected,
    input  logic                      hbm_rsp_error
);
    typedef enum logic [2:0] {IDLE, REQ_FIRST, RSP_FIRST, REQ_NEXT, RSP_NEXT, RETIRE} state_e;
    state_e state_r;
    logic [HBM_ADDR_WIDTH-1:0] beat_r;
    logic [BYTE_BITS-1:0] offset_r;
    logic [1:0] size_r;
    logic crossing_r, corrected_r, error_r;
    logic [63:0] payload_r;

`ifndef SYNTHESIS
    initial begin
        if (HBM_DATA_BITS < 64 || HBM_DATA_BITS % 8 != 0 ||
            (BEAT_BYTES & (BEAT_BYTES - 1)) != 0 || ADDR_WIDTH < BYTE_BITS ||
            HBM_ADDR_WIDTH < 1 || HBM_TAG_WIDTH < 1) begin
            $fatal(1, "VX_dxa_v2_hbm_read: unsupported beat or address width");
        end
    end
`endif

    logic [ADDR_WIDTH:0] last_addr_w;
    logic [BYTE_BITS:0] bytes_in_first_w;
    logic [63:0] first_data_w, second_data_w, valid_bytes_w;
    logic response_fault_w;

    assign last_addr_w      = {1'b0, dxa_req_addr} + ((ADDR_WIDTH+1)'(1) << dxa_req_size) - (ADDR_WIDTH+1)'(1);
    assign bytes_in_first_w = (BYTE_BITS+1)'(BEAT_BYTES) - (BYTE_BITS+1)'(offset_r);
    assign first_data_w     = 64'(hbm_rsp_data >> {offset_r, 3'b0});
    assign second_data_w    = 64'(hbm_rsp_data) << {bytes_in_first_w, 3'b0};
    assign response_fault_w = hbm_rsp_error || (hbm_rsp_tag != READ_TAG) || hbm_rsp_write;
    always_comb begin
        case (size_r)
            2'd0: begin valid_bytes_w = 64'hff; end
            2'd1: begin valid_bytes_w = 64'hffff; end
            2'd2: begin valid_bytes_w = 64'hffffffff; end
            default: begin valid_bytes_w = '1; end
        endcase
    end

    assign dxa_req_ready     = !reset && (state_r == IDLE);
    assign dxa_rsp_valid     = !reset && (state_r == RETIRE);
    assign dxa_rsp_data      = payload_r;
    assign dxa_rsp_error     = error_r;
    assign dxa_rsp_corrected = corrected_r && !error_r;
    assign hbm_req_valid     = !reset && ((state_r == REQ_FIRST) || (state_r == REQ_NEXT));
    assign hbm_req_addr      = beat_r + HBM_ADDR_WIDTH'(state_r == REQ_NEXT);
    assign hbm_req_tag       = READ_TAG;
    assign hbm_rsp_ready     = !reset && ((state_r == RSP_FIRST) || (state_r == RSP_NEXT));

    always_ff @(posedge clk) begin
        if (reset) begin
            state_r     <= IDLE;
            beat_r      <= '0;
            offset_r    <= '0;
            size_r      <= '0;
            crossing_r  <= 1'b0;
            corrected_r <= 1'b0;
            error_r     <= 1'b0;
            payload_r   <= '0;
        end else begin
            case (state_r)
                IDLE: begin
                    if (dxa_req_valid) begin
                        beat_r      <= HBM_ADDR_WIDTH'(dxa_req_addr >> BYTE_BITS);
                        offset_r    <= BYTE_BITS'(dxa_req_addr);
                        size_r      <= dxa_req_size;
                        crossing_r  <= (last_addr_w >> BYTE_BITS) != ({1'b0, dxa_req_addr} >> BYTE_BITS);
                        corrected_r <= 1'b0;
                        payload_r   <= '0;
                        error_r     <= (last_addr_w >= ((ADDR_WIDTH+1)'(1) << EFFECTIVE_BITS));
                        state_r     <= (last_addr_w >= ((ADDR_WIDTH+1)'(1) << EFFECTIVE_BITS)) ? RETIRE : REQ_FIRST;
                    end
                end
                REQ_FIRST, REQ_NEXT: begin
                    if (hbm_req_ready) begin
                        state_r <= (state_r == REQ_FIRST) ? RSP_FIRST : RSP_NEXT;
                    end
                end
                RSP_FIRST, RSP_NEXT: begin
                    if (hbm_rsp_valid) begin
                        error_r     <= response_fault_w;
                        corrected_r <= corrected_r || hbm_rsp_corrected;
                        if (response_fault_w) begin
                            payload_r <= '0;
                            state_r <= RETIRE;
                        end else if (state_r == RSP_FIRST) begin
                            payload_r <= first_data_w & valid_bytes_w;
                            state_r <= crossing_r ? REQ_NEXT : RETIRE;
                        end else begin
                            payload_r <= (payload_r | second_data_w) & valid_bytes_w;
                            state_r <= RETIRE;
                        end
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
        hbm_req_valid && !hbm_req_ready |=> hbm_req_valid && $stable({hbm_req_addr, hbm_req_tag}));
    assert property (@(posedge clk) disable iff (reset)
        dxa_rsp_valid && !dxa_rsp_ready |=>
            dxa_rsp_valid && $stable({dxa_rsp_data, dxa_rsp_error, dxa_rsp_corrected}))
        else $fatal(1, "DXA HBM response changed under backpressure");
`endif
endmodule

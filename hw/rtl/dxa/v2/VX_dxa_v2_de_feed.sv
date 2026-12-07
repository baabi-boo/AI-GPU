// SPDX-License-Identifier: Apache-2.0

// Reads a contiguous compressed frame in aligned 1/2/4/8 byte accesses.
// A stop drains the already presented memory command and its response.
module VX_dxa_v2_de_feed #(
    parameter integer ADDR_WIDTH = 48
) (
    input  logic                     clk,
    input  logic                     reset,
    input  logic                     start,
    input  logic                     stop,
    input  logic [ADDR_WIDTH-1:0]    base_addr,
    input  logic [31:0]              input_bytes,
    output logic                     active,
    output logic                     error,
    output logic [31:0]              bytes_left,

    output logic                     mem_req_valid,
    input  logic                     mem_req_ready,
    output logic [ADDR_WIDTH-1:0]    mem_req_addr,
    output logic [1:0]               mem_req_size,
    input  logic                     mem_rsp_valid,
    output logic                     mem_rsp_ready,
    input  logic [63:0]              mem_rsp_data,
    input  logic                     mem_rsp_error,

    output logic                     de_in_valid,
    input  logic                     de_in_ready,
    output logic [7:0]               de_in_data
);
    typedef enum logic [1:0] {FEED_IDLE, FEED_REQ, FEED_RSP, FEED_SEND} feed_state_e;
    feed_state_e state_r;
    logic [ADDR_WIDTH-1:0] addr_r;
    logic [31:0] left_r;
    logic [3:0] beat_left_r;
    logic error_r;
    logic [63:0] buffer_r;

    assign active        = (state_r != FEED_IDLE);
    assign error         = error_r;
    assign bytes_left    = left_r;
    assign mem_req_valid = (state_r == FEED_REQ);
    assign mem_req_addr  = addr_r;
    assign mem_rsp_ready = (state_r == FEED_RSP);
    assign de_in_valid   = (state_r == FEED_SEND) && !stop;
    assign de_in_data    = buffer_r[7:0];

    always_comb begin
        if ((left_r >= 8) && (addr_r[2:0] == '0)) begin
            mem_req_size = 2'd3;
        end else if ((left_r >= 4) && (addr_r[1:0] == '0)) begin
            mem_req_size = 2'd2;
        end else if ((left_r >= 2) && !addr_r[0]) begin
            mem_req_size = 2'd1;
        end else begin
            mem_req_size = 2'd0;
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state_r     <= FEED_IDLE;
            addr_r      <= '0;
            left_r      <= '0;
            beat_left_r <= '0;
            error_r     <= 1'b0;
            buffer_r    <= '0;
        end else begin
            case (state_r)
                FEED_IDLE: begin
                    if (start) begin
                        addr_r  <= base_addr;
                        left_r  <= input_bytes;
                        error_r <= 1'b0;
                        state_r <= FEED_REQ;
                    end
                end
                FEED_REQ: begin
                    if (mem_req_ready) begin
                        beat_left_r <= 4'd1 << mem_req_size;
                        state_r     <= FEED_RSP;
                    end
                end
                FEED_RSP: begin
                    if (mem_rsp_valid) begin
                        if (stop || mem_rsp_error) begin
                            error_r <= mem_rsp_error && !stop;
                            state_r <= FEED_IDLE;
                        end else begin
                            buffer_r <= mem_rsp_data;
                            state_r  <= FEED_SEND;
                        end
                    end
                end
                FEED_SEND: begin
                    if (stop) begin
                        state_r <= FEED_IDLE;
                    end else if (de_in_ready) begin
                        addr_r      <= addr_r + ADDR_WIDTH'(1);
                        left_r      <= left_r - 32'd1;
                        beat_left_r <= beat_left_r - 4'd1;
                        buffer_r    <= buffer_r >> 8;
                        if (left_r == 32'd1) begin
                            state_r <= FEED_IDLE;
                        end else if (beat_left_r == 4'd1) begin
                            state_r <= FEED_REQ;
                        end
                    end
                end
                default: begin
                    state_r <= FEED_IDLE;
                end
            endcase
        end
    end
endmodule

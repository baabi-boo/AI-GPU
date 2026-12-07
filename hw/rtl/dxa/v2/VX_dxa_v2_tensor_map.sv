// SPDX-License-Identifier: Apache-2.0

// One address calculation in flight. The descriptor and tile indices remain
// stable from input transfer through result transfer.
module VX_dxa_v2_tensor_map #(
    parameter integer ADDR_WIDTH = 48,
    parameter integer DIM_WIDTH  = 16,
    localparam integer COORD_WIDTH = 2 * DIM_WIDTH + 4,
    localparam integer ACC_WIDTH   = ADDR_WIDTH + DIM_WIDTH + 3
) (
    input  logic                              clk,
    input  logic                              reset,
    input  logic                              req_valid,
    output logic                              req_ready,
    input  logic [2:0]                        rank,
    input  logic [1:0]                        elem_log2,
    input  logic [ADDR_WIDTH-1:0]             base_addr,
    input  logic [4:0][DIM_WIDTH-1:0]         shape,
    input  logic [4:0][DIM_WIDTH:0]           origin,
    input  logic [4:0][DIM_WIDTH-1:0]         tile_index,
    input  logic [4:0][ADDR_WIDTH-1:0]        strides,
    input  logic                              im2col,
    input  logic [DIM_WIDTH-1:0]              batch,
    input  logic [1:0][DIM_WIDTH-1:0]         step,
    input  logic [1:0][DIM_WIDTH-1:0]         dilation,
    input  logic [1:0][DIM_WIDTH-1:0]         pad,

    output logic                              rsp_valid,
    input  logic                              rsp_ready,
    output logic [ADDR_WIDTH-1:0]             rsp_addr,
    output logic                              rsp_oob,
    output logic                              rsp_overflow
);
    typedef enum logic [1:0] {MAP_IDLE, MAP_ACCUM, MAP_RESULT} map_state_e;
    map_state_e state_r;
    logic [2:0] axis_r;
    logic [ACC_WIDTH-1:0] addr_r;
    logic oob_r;

    function automatic logic signed [COORD_WIDTH-1:0] tile_coord(input logic [2:0] axis);
        tile_coord = $signed(COORD_WIDTH'($signed(origin[axis])))
                   + $signed(COORD_WIDTH'({1'b0, tile_index[axis]}));
    endfunction

    logic signed [COORD_WIDTH-1:0] coord_w, image_w, kernel_w, step_w, dilation_w, pad_w;
    logic xy_w, axis_oob_w;
    logic [2:0] last_axis_w;
    logic [ACC_WIDTH-1:0] term_w, end_addr_w;

    assign xy_w = (axis_r == 3'd2);
    assign image_w = tile_coord(xy_w ? 3'd2 : 3'd1);
    assign kernel_w = tile_coord(xy_w ? 3'd4 : 3'd3);
    assign step_w = $signed(COORD_WIDTH'({1'b0, step[xy_w]}));
    assign dilation_w = $signed(COORD_WIDTH'({1'b0, dilation[xy_w]}));
    assign pad_w = $signed(COORD_WIDTH'({1'b0, pad[xy_w]}));

    always_comb begin
        coord_w = tile_coord(axis_r);
        if (im2col) begin
            case (axis_r)
                3'd1, 3'd2: begin
                    coord_w = image_w * step_w + kernel_w * dilation_w - pad_w;
                end
                3'd3: begin
                    coord_w = $signed(COORD_WIDTH'({1'b0, batch}));
                end
                default: begin
                    coord_w = tile_coord(3'd0);
                end
            endcase
        end
    end

    assign last_axis_w = im2col ? 3'd3 : rank - 3'd1;
    assign axis_oob_w = (coord_w < 0) || (coord_w >= $signed(COORD_WIDTH'({1'b0, shape[axis_r]})));
    assign term_w = ACC_WIDTH'(strides[axis_r]) * ACC_WIDTH'(coord_w[DIM_WIDTH-1:0]);
    assign end_addr_w = addr_r + (ACC_WIDTH'(1) << elem_log2) - ACC_WIDTH'(1);

    assign req_ready    = (state_r == MAP_IDLE);
    assign rsp_valid    = (state_r == MAP_RESULT);
    assign rsp_addr     = addr_r[ADDR_WIDTH-1:0];
    assign rsp_oob      = oob_r;
    assign rsp_overflow = !oob_r && (end_addr_w >= (ACC_WIDTH'(1) << ADDR_WIDTH));

    always_ff @(posedge clk) begin
        if (reset) begin
            state_r <= MAP_IDLE;
            axis_r  <= '0;
            addr_r  <= '0;
            oob_r   <= 1'b0;
        end else begin
            case (state_r)
                MAP_IDLE: begin
                    if (req_valid) begin
                        axis_r  <= '0;
                        addr_r  <= ACC_WIDTH'(base_addr);
                        oob_r   <= 1'b0;
                        state_r <= MAP_ACCUM;
                    end
                end
                MAP_ACCUM: begin
                    if (axis_oob_w) begin
                        oob_r <= 1'b1;
                    end else begin
                        addr_r <= addr_r + term_w;
                    end
                    if (axis_r == last_axis_w) begin
                        state_r <= MAP_RESULT;
                    end else begin
                        axis_r <= axis_r + 3'd1;
                    end
                end
                MAP_RESULT: begin
                    if (rsp_ready) begin
                        state_r <= MAP_IDLE;
                    end
                end
                default: begin
                    state_r <= MAP_IDLE;
                end
            endcase
        end
    end
endmodule

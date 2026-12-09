// SPDX-License-Identifier: Apache-2.0

// Pre-admission policy for the optional audited, uncompressed rank-five
// stock profile. The parent still owns the selected source lease and its
// epoch. This predicate neither issues a request nor validates the record
// that the stock descriptor fetcher actually reads.
module VX_dxa_v2_guarded_affine5_profile #(
    parameter integer ADDR_WIDTH = 48,
    parameter integer LMEM_ADDR_WIDTH = 18,
    parameter integer DIM_WIDTH = 16,
    localparam integer COUNT_WIDTH = LMEM_ADDR_WIDTH + 1
) (
    input  wire [LMEM_ADDR_WIDTH-1:0] bind_lmem_base,
    input  wire [COUNT_WIDTH-1:0] bind_lmem_window_base,
    input  wire [COUNT_WIDTH-1:0] bind_lmem_window_end,
    input  wire [2:0] bind_rank,
    input  wire [1:0] bind_elem_log2,
    input  wire [ADDR_WIDTH-1:0] bind_source_base,
    input  wire [4:0][DIM_WIDTH-1:0] bind_shape,
    input  wire [4:0][DIM_WIDTH-1:0] bind_extent,
    input  wire [4:0][DIM_WIDTH:0] bind_origin,
    input  wire [4:0][ADDR_WIDTH-1:0] bind_strides,
    input  wire [COUNT_WIDTH-1:0] bind_expected_bytes,
    input  wire [63:0] bind_oob_fill,
    input  wire [1:0] bind_swizzle,
    input  wire bind_im2col,
    input  wire [DIM_WIDTH-1:0] bind_batch,
    input  wire [1:0][DIM_WIDTH-1:0] bind_step,
    input  wire [1:0][DIM_WIDTH-1:0] bind_dilation,
    input  wire [1:0][DIM_WIDTH-1:0] bind_pad,
    input  wire bind_decompress,
    input  wire [1:0] bind_codec,
    input  wire [31:0] bind_input_bytes,
    input  wire [31:0] offered_source_base,
    input  wire [32:0] offered_source_end,
    output logic bind_profile_ok
);
    localparam bit WIDTHS_OK = ADDR_WIDTH >= 32 && ADDR_WIDTH <= 48
        && LMEM_ADDR_WIDTH >= 7 && LMEM_ADDR_WIDTH <= 30
        && DIM_WIDTH >= 2 && DIM_WIDTH <= 16;
    localparam integer SOURCE_SUM_WIDTH = ((ADDR_WIDTH > 33) ? ADDR_WIDTH : 33) + 3;
    localparam logic [32:0] STOCK_SOURCE_END = 33'h0_8000_0000;
    localparam logic [COUNT_WIDTH:0] LMEM_LIMIT = (COUNT_WIDTH+1)'(1) << LMEM_ADDR_WIDTH;

    wire shape_ok = bind_shape == {5{DIM_WIDTH'(2)}}
        && bind_extent[3:0] == {4{DIM_WIDTH'(2)}} && bind_origin == '0;
    wire extent_count_ok =
        (bind_extent[4] == DIM_WIDTH'(2) && bind_expected_bytes == COUNT_WIDTH'(32))
        || (bind_extent[4] == DIM_WIDTH'(3) && bind_expected_bytes == COUNT_WIDTH'(48));
    wire modes_ok = bind_rank == 3'd5 && bind_elem_log2 == 2'd0
        && !bind_decompress && bind_codec == 2'd0 && bind_input_bytes == 32'd0
        && !bind_im2col && bind_swizzle == 2'd0 && bind_batch == '0
        && bind_step == '0 && bind_dilation == '0 && bind_pad == '0
        && bind_oob_fill[63:8] == '0;

    wire [4:0] stride_positive;
    for (genvar axis = 0; axis < 5; ++axis) begin : g_stride
        assign stride_positive[axis] = bind_strides[axis] != '0;
    end

    // Shape two and origin zero make the conservative highest offset the
    // sum of the five original strides. Include the final byte, and allow
    // no wrap or truncation even on a descriptor that must be rejected.
    wire [SOURCE_SUM_WIDTH-1:0] source_end =
        (SOURCE_SUM_WIDTH'(bind_source_base) + SOURCE_SUM_WIDTH'(bind_strides[0]))
        + (SOURCE_SUM_WIDTH'(bind_strides[1]) + SOURCE_SUM_WIDTH'(bind_strides[2]))
        + (SOURCE_SUM_WIDTH'(bind_strides[3]) + SOURCE_SUM_WIDTH'(bind_strides[4]))
        + SOURCE_SUM_WIDTH'(1);
    wire source_ok = (&stride_positive)
        && offered_source_base[6:0] == 7'd0
        && offered_source_end == {1'b0, offered_source_base} + 33'd128
        && offered_source_end <= STOCK_SOURCE_END
        && SOURCE_SUM_WIDTH'(bind_source_base) >= SOURCE_SUM_WIDTH'(offered_source_base)
        && source_end <= SOURCE_SUM_WIDTH'(offered_source_end);

    wire [COUNT_WIDTH:0] destination_end =
        (COUNT_WIDTH+1)'(bind_lmem_base) + (COUNT_WIDTH+1)'(bind_expected_bytes);
    wire destination_ok = (bind_lmem_base & LMEM_ADDR_WIDTH'(7)) == '0
        && COUNT_WIDTH'(bind_lmem_base) >= bind_lmem_window_base
        && destination_end <= (COUNT_WIDTH+1)'(bind_lmem_window_end)
        && (COUNT_WIDTH+1)'(bind_lmem_window_end) <= LMEM_LIMIT;

    // Any known fill byte is allowed. In four-state simulation an unknown
    // field cannot assert the qualification, including this free payload.
    always_comb begin
        bind_profile_ok = 1'b0;
        case (^bind_oob_fill[7:0])
            1'b0, 1'b1: begin
                if (WIDTHS_OK && shape_ok && extent_count_ok && modes_ok && source_ok && destination_ok)
                    bind_profile_ok = 1'b1;
            end
            default: begin end
        endcase
    end
endmodule

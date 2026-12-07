// SPDX-License-Identifier: Apache-2.0

module VX_dxa_v2_engine #(
    parameter integer ADDR_WIDTH      = 48,
    parameter integer LMEM_ADDR_WIDTH = 18,
    parameter integer DIM_WIDTH       = 16,
    parameter integer NUM_CTA         = 8,
    parameter integer TAG_WIDTH       = 8,
    localparam integer CTA_WIDTH      = (NUM_CTA > 1) ? $clog2(NUM_CTA) : 1,
    localparam integer COUNT_WIDTH    = LMEM_ADDR_WIDTH + 1
) (
    input  logic                                clk,
    input  logic                                reset,

    input  logic                                cmd_valid,
    output logic                                cmd_ready,
    input  logic [TAG_WIDTH-1:0]                cmd_tag,
    input  logic [2:0]                          cmd_rank,
    input  logic [1:0]                          cmd_elem_log2,
    input  logic [ADDR_WIDTH-1:0]               cmd_source_base,
    input  logic [LMEM_ADDR_WIDTH-1:0]          cmd_lmem_base,
    input  logic [4:0][DIM_WIDTH-1:0]           cmd_shape,
    input  logic [4:0][DIM_WIDTH-1:0]           cmd_extent,
    input  logic [4:0][DIM_WIDTH:0]             cmd_origin,
    input  logic [4:0][ADDR_WIDTH-1:0]          cmd_strides,
    input  logic [NUM_CTA-1:0]                  cmd_cta_mask,
    input  logic [COUNT_WIDTH-1:0]              cmd_expected_bytes,
    input  logic [63:0]                         cmd_oob_fill,
    input  logic [1:0]                          cmd_swizzle,
    input  logic                                cmd_im2col,
    input  logic [DIM_WIDTH-1:0]                cmd_batch,
    input  logic [1:0][DIM_WIDTH-1:0]           cmd_step,
    input  logic [1:0][DIM_WIDTH-1:0]           cmd_dilation,
    input  logic [1:0][DIM_WIDTH-1:0]           cmd_pad,
    input  logic                                cmd_decompress,
    input  logic [1:0]                          cmd_codec,
    input  logic [31:0]                         cmd_input_bytes,

    output logic                                expect_valid,
    input  logic                                expect_ready,
    output logic [TAG_WIDTH-1:0]                expect_tag,
    output logic [NUM_CTA-1:0]                  expect_cta_mask,
    output logic [COUNT_WIDTH-1:0]              expect_bytes,

    output logic                                gmem_req_valid,
    input  logic                                gmem_req_ready,
    output logic [ADDR_WIDTH-1:0]               gmem_req_addr,
    output logic [1:0]                          gmem_req_size,
    input  logic                                gmem_rsp_valid,
    output logic                                gmem_rsp_ready,
    input  logic [63:0]                         gmem_rsp_data,
    input  logic                                gmem_rsp_error,

    output logic                                lmem_req_valid,
    input  logic                                lmem_req_ready,
    output logic [CTA_WIDTH-1:0]                lmem_req_cta,
    output logic [LMEM_ADDR_WIDTH-1:0]          lmem_req_addr,
    output logic [1:0]                          lmem_req_size,
    output logic [63:0]                         lmem_req_data,
    input  logic                                lmem_rsp_valid,
    output logic                                lmem_rsp_ready,
    input  logic                                lmem_rsp_error,

    output logic                                de_reset,
    output logic                                de_req_valid,
    input  logic                                de_req_ready,
    output logic [1:0]                          de_req_codec,
    output logic [31:0]                         de_req_input_bytes,
    output logic [31:0]                         de_req_output_bytes,
    output logic                                de_in_valid,
    input  logic                                de_in_ready,
    output logic [7:0]                          de_in_data,
    input  logic                                de_out_valid,
    output logic                                de_out_ready,
    input  logic [7:0]                          de_out_data,
    input  logic                                de_out_last,
    input  logic                                de_rsp_valid,
    output logic                                de_rsp_ready,
    input  logic [2:0]                          de_rsp_error,

    output logic                                done_valid,
    input  logic                                done_ready,
    output logic [TAG_WIDTH-1:0]                done_tag,
    output logic [NUM_CTA-1:0]                  done_cta_mask,
    output logic [3:0]                          done_status,
    output logic [2:0]                          done_codec_status,
    output logic [NUM_CTA-1:0][COUNT_WIDTH-1:0] done_bytes
);
    localparam integer PROD_WIDTH = COUNT_WIDTH + DIM_WIDTH;
    localparam logic [COUNT_WIDTH:0] LMEM_CAPACITY = (COUNT_WIDTH+1)'(1) << LMEM_ADDR_WIDTH;
    typedef enum logic [3:0] {
        OK = 0, BAD_DESC, SOURCE_OVERFLOW, GMEM_ERROR, LMEM_ERROR, DE_ERROR, DE_LENGTH
    } status_e;
    typedef enum logic [3:0] {
        IDLE, CHECK_DESC, EXPECT, MAP_REQ, MAP_RSP, GMEM_REQ, GMEM_RSP,
        DE_REQ, DE_GATHER, LMEM_REQ, LMEM_RSP, DE_STATUS, DE_DRAIN, DONE
    } state_e;

    state_e state_r;
    status_e status_r;
    logic [TAG_WIDTH-1:0] tag_r;
    logic [2:0] rank_r, check_axis_r;
    logic [1:0] elem_log2_r, swizzle_r, codec_r;
    logic [NUM_CTA-1:0] cta_mask_r, pending_r;
    logic [NUM_CTA-1:0][COUNT_WIDTH-1:0] committed_r;
    logic [ADDR_WIDTH-1:0] source_base_r, read_addr_r;
    logic [LMEM_ADDR_WIDTH-1:0] lmem_base_r, lmem_offset_r;
    logic [COUNT_WIDTH-1:0] expected_r, product_r, decoded_r;
    logic [63:0] fill_r, data_r;
    logic [4:0][DIM_WIDTH-1:0] shape_r, extent_r, index_r, next_index_w;
    logic [4:0][DIM_WIDTH:0] origin_r;
    logic [4:0][ADDR_WIDTH-1:0] strides_r;
    logic im2col_r, decompress_r;
    logic [DIM_WIDTH-1:0] batch_r;
    logic [1:0][DIM_WIDTH-1:0] step_r, dilation_r, pad_r;
    logic [31:0] input_bytes_r;
    logic codec_active_r, codec_done_r, codec_last_r;
    logic [2:0] codec_status_r, elem_offset_r;

    logic [3:0] elem_bytes_w;
    logic [PROD_WIDTH-1:0] product_w;
    logic [COUNT_WIDTH:0] reserved_bytes_w, row_mask_w;
    logic [ADDR_WIDTH:0] compressed_end_w;
    logic [2:0] row_log2_w, group_mask_w;
    logic basic_desc_valid_w, axis_desc_valid_w;
    logic [LMEM_ADDR_WIDTH-1:0] group_xor_w;
    logic last_elem_w;
    logic [CTA_WIDTH-1:0] target_w;
    logic [NUM_CTA-1:0] target_bit_w;

    logic map_req_ready, map_rsp_valid, map_rsp_oob, map_rsp_overflow;
    logic [ADDR_WIDTH-1:0] map_rsp_addr;
    logic feed_mem_req_valid, feed_mem_rsp_ready, feed_active, feed_error;
    logic [ADDR_WIDTH-1:0] feed_mem_req_addr;
    logic [1:0] feed_mem_req_size;
    logic [31:0] feed_bytes_left;

`ifndef SYNTHESIS
    initial begin
        if (ADDR_WIDTH < 32 || ADDR_WIDTH > 64 || LMEM_ADDR_WIDTH < 7 || LMEM_ADDR_WIDTH > 30 ||
            DIM_WIDTH < 1 || DIM_WIDTH > 32 || NUM_CTA < 1 || TAG_WIDTH < 1) begin
            $fatal(1, "VX_dxa_v2_engine: unsupported parameter combination");
        end
    end
`endif

    always_comb begin
        row_log2_w = 3'd0;
        group_mask_w = 3'b000;
        case (swizzle_r)
            2'd1: begin
                row_log2_w = 3'd5;
                group_mask_w = 3'b001;
            end
            2'd2: begin
                row_log2_w = 3'd6;
                group_mask_w = 3'b011;
            end
            2'd3: begin
                row_log2_w = 3'd7;
                group_mask_w = 3'b111;
            end
            default: begin
                row_log2_w = 3'd0;
            end
        endcase
    end

    assign elem_bytes_w     = 4'd1 << elem_log2_r;
    assign product_w        = PROD_WIDTH'(product_r) * PROD_WIDTH'(extent_r[check_axis_r]);
    assign row_mask_w       = ((COUNT_WIDTH+1)'(1) << row_log2_w) - (COUNT_WIDTH+1)'(1);
    assign reserved_bytes_w = ((COUNT_WIDTH+1)'(product_w) + row_mask_w) & ~row_mask_w;
    assign compressed_end_w = {1'b0, source_base_r} + (ADDR_WIDTH+1)'(input_bytes_r) - (ADDR_WIDTH+1)'(1);

    assign basic_desc_valid_w =
        (rank_r >= 3'd1) && (rank_r <= 3'd5) && (|cta_mask_r) &&
        ((lmem_base_r & LMEM_ADDR_WIDTH'(elem_bytes_w - 4'd1)) == '0) &&
        ((lmem_base_r & LMEM_ADDR_WIDTH'(row_mask_w)) == '0) &&
        (!im2col_r || (rank_r == 3'd5 && !decompress_r &&
            (|step_r[0]) && (|step_r[1]) && (|dilation_r[0]) && (|dilation_r[1]))) &&
        (!decompress_r || ((|input_bytes_r) && !compressed_end_w[ADDR_WIDTH]));

    assign axis_desc_valid_w = (|extent_r[check_axis_r]) &&
        (decompress_r || (im2col_r && check_axis_r == 3'd4) || (|shape_r[check_axis_r]));
    assign group_xor_w = ((lmem_offset_r >> row_log2_w) & LMEM_ADDR_WIDTH'(group_mask_w)) << 4;
    assign last_elem_w = (COUNT_WIDTH'(lmem_offset_r) + COUNT_WIDTH'(elem_bytes_w)) == expected_r;

    always_comb begin
        logic carry;
        next_index_w = index_r;
        carry = 1'b1;
        for (integer axis = 0; axis < 5; ++axis) begin
            if (carry && 3'(axis) < rank_r) begin
                if (index_r[axis] + DIM_WIDTH'(1) == extent_r[axis]) begin
                    next_index_w[axis] = '0;
                end else begin
                    next_index_w[axis] = index_r[axis] + DIM_WIDTH'(1);
                    carry = 1'b0;
                end
            end
        end
    end

    always_comb begin
        target_w = '0;
        target_bit_w = '0;
        for (integer i = 0; i < NUM_CTA; ++i) begin
            if (pending_r[i] && !(|target_bit_w)) begin
                target_w = CTA_WIDTH'(i);
                target_bit_w[i] = 1'b1;
            end
        end
    end

    VX_dxa_v2_tensor_map #(
        .ADDR_WIDTH (ADDR_WIDTH),
        .DIM_WIDTH (DIM_WIDTH)
    ) u_map (
        .clk, .reset,
        .req_valid (state_r == MAP_REQ), .req_ready (map_req_ready),
        .rank (rank_r), .elem_log2 (elem_log2_r), .base_addr (source_base_r),
        .shape (shape_r), .origin (origin_r), .tile_index (index_r), .strides (strides_r),
        .im2col (im2col_r), .batch (batch_r), .step (step_r), .dilation (dilation_r), .pad (pad_r),
        .rsp_valid (map_rsp_valid), .rsp_ready (state_r == MAP_RSP),
        .rsp_addr (map_rsp_addr), .rsp_oob (map_rsp_oob), .rsp_overflow (map_rsp_overflow)
    );

    VX_dxa_v2_de_feed #(
        .ADDR_WIDTH (ADDR_WIDTH)
    ) u_de_feed (
        .clk, .reset,
        .start (de_req_valid && de_req_ready),
        .stop (de_reset || codec_done_r),
        .base_addr (source_base_r), .input_bytes (input_bytes_r),
        .active (feed_active), .error (feed_error), .bytes_left (feed_bytes_left),
        .mem_req_valid (feed_mem_req_valid), .mem_req_ready (decompress_r && gmem_req_ready),
        .mem_req_addr (feed_mem_req_addr), .mem_req_size (feed_mem_req_size),
        .mem_rsp_valid (decompress_r && gmem_rsp_valid), .mem_rsp_ready (feed_mem_rsp_ready),
        .mem_rsp_data (gmem_rsp_data), .mem_rsp_error (gmem_rsp_error),
        .de_in_valid, .de_in_ready, .de_in_data
    );

    assign cmd_ready = (state_r == IDLE);
    assign expect_valid = (state_r == EXPECT);
    assign expect_tag = tag_r;
    assign expect_cta_mask = cta_mask_r;
    assign expect_bytes = expected_r;

    assign gmem_req_valid = decompress_r ? feed_mem_req_valid : (state_r == GMEM_REQ);
    assign gmem_req_addr = decompress_r ? feed_mem_req_addr : read_addr_r;
    assign gmem_req_size = decompress_r ? feed_mem_req_size : elem_log2_r;
    assign gmem_rsp_ready = decompress_r ? feed_mem_rsp_ready : (state_r == GMEM_RSP);
    assign lmem_req_valid = (state_r == LMEM_REQ);
    assign lmem_req_cta = target_w;
    assign lmem_req_addr = lmem_base_r + (lmem_offset_r ^ group_xor_w);
    assign lmem_req_size = elem_log2_r;
    assign lmem_req_data = data_r;
    assign lmem_rsp_ready = (state_r == LMEM_RSP);

    assign de_reset = reset || (state_r == DE_DRAIN);
    assign de_req_valid = (state_r == DE_REQ);
    assign de_req_codec = codec_r;
    assign de_req_input_bytes = input_bytes_r;
    assign de_req_output_bytes = 32'(expected_r);
    assign de_out_ready = (state_r == DE_GATHER) && !feed_error && !codec_done_r;
    assign de_rsp_ready = codec_active_r && !codec_done_r && !de_reset;

    assign done_valid = (state_r == DONE);
    assign done_tag = tag_r;
    assign done_cta_mask = cta_mask_r;
    assign done_status = status_r;
    assign done_codec_status = codec_status_r;
    assign done_bytes = committed_r;

    task automatic fail_transfer(input status_e failure);
        status_r <= failure;
        state_r <= codec_active_r ? DE_DRAIN : DONE;
    endtask

    always_ff @(posedge clk) begin
        if (reset) begin
            state_r        <= IDLE;
            status_r       <= OK;
            tag_r          <= '0;
            rank_r         <= '0;
            check_axis_r   <= '0;
            elem_log2_r    <= '0;
            swizzle_r      <= '0;
            codec_r        <= '0;
            cta_mask_r     <= '0;
            pending_r      <= '0;
            committed_r    <= '0;
            source_base_r  <= '0;
            read_addr_r    <= '0;
            lmem_base_r    <= '0;
            lmem_offset_r  <= '0;
            expected_r     <= '0;
            product_r      <= '0;
            decoded_r      <= '0;
            fill_r         <= '0;
            data_r         <= '0;
            shape_r        <= '0;
            extent_r       <= '0;
            origin_r       <= '0;
            index_r        <= '0;
            strides_r      <= '0;
            im2col_r       <= 1'b0;
            decompress_r   <= 1'b0;
            batch_r        <= '0;
            step_r         <= '0;
            dilation_r     <= '0;
            pad_r          <= '0;
            input_bytes_r  <= '0;
            codec_active_r <= 1'b0;
            codec_done_r   <= 1'b0;
            codec_last_r   <= 1'b0;
            codec_status_r <= '0;
            elem_offset_r  <= '0;
        end else begin
            if (de_rsp_valid && de_rsp_ready) begin
                codec_done_r <= 1'b1;
                codec_status_r <= de_rsp_error;
            end

            case (state_r)
                IDLE: begin
                    if (cmd_valid) begin
                        status_r       <= OK;
                        tag_r          <= cmd_tag;
                        rank_r         <= cmd_rank;
                        check_axis_r   <= '0;
                        elem_log2_r    <= cmd_elem_log2;
                        swizzle_r      <= cmd_swizzle;
                        codec_r        <= cmd_codec;
                        cta_mask_r     <= cmd_cta_mask;
                        pending_r      <= '0;
                        committed_r    <= '0;
                        source_base_r  <= cmd_source_base;
                        lmem_base_r    <= cmd_lmem_base;
                        lmem_offset_r  <= '0;
                        expected_r     <= cmd_expected_bytes;
                        product_r      <= COUNT_WIDTH'(1) << cmd_elem_log2;
                        decoded_r      <= '0;
                        fill_r         <= cmd_oob_fill;
                        data_r         <= '0;
                        shape_r        <= cmd_shape;
                        extent_r       <= cmd_extent;
                        origin_r       <= cmd_origin;
                        index_r        <= '0;
                        strides_r      <= cmd_strides;
                        im2col_r       <= cmd_im2col;
                        decompress_r   <= cmd_decompress;
                        batch_r        <= cmd_batch;
                        step_r         <= cmd_step;
                        dilation_r     <= cmd_dilation;
                        pad_r          <= cmd_pad;
                        input_bytes_r  <= cmd_input_bytes;
                        codec_active_r <= 1'b0;
                        codec_done_r   <= 1'b0;
                        codec_last_r   <= 1'b0;
                        codec_status_r <= '0;
                        elem_offset_r  <= '0;
                        state_r        <= CHECK_DESC;
                    end
                end
                CHECK_DESC: begin
                    if (!basic_desc_valid_w || !axis_desc_valid_w || product_w > PROD_WIDTH'(LMEM_CAPACITY)) begin
                        fail_transfer(BAD_DESC);
                    end else if (check_axis_r == rank_r - 3'd1) begin
                        if (product_w != PROD_WIDTH'(expected_r) ||
                            (COUNT_WIDTH+1)'(lmem_base_r) + reserved_bytes_w > LMEM_CAPACITY) begin
                            fail_transfer(BAD_DESC);
                        end else begin
                            state_r <= EXPECT;
                        end
                    end else begin
                        product_r <= COUNT_WIDTH'(product_w);
                        check_axis_r <= check_axis_r + 3'd1;
                    end
                end
                EXPECT: begin
                    if (expect_ready) begin
                        state_r <= decompress_r ? DE_REQ : MAP_REQ;
                    end
                end
                MAP_REQ: begin
                    if (map_req_ready) begin
                        state_r <= MAP_RSP;
                    end
                end
                MAP_RSP: begin
                    if (map_rsp_valid) begin
                        if (map_rsp_oob) begin
                            data_r <= fill_r;
                            pending_r <= cta_mask_r;
                            state_r <= LMEM_REQ;
                        end else if (map_rsp_overflow) begin
                            fail_transfer(SOURCE_OVERFLOW);
                        end else begin
                            read_addr_r <= map_rsp_addr;
                            state_r <= GMEM_REQ;
                        end
                    end
                end
                GMEM_REQ: begin
                    if (gmem_req_ready) begin
                        state_r <= GMEM_RSP;
                    end
                end
                GMEM_RSP: begin
                    if (gmem_rsp_valid) begin
                        if (gmem_rsp_error) begin
                            fail_transfer(GMEM_ERROR);
                        end else begin
                            data_r <= gmem_rsp_data;
                            pending_r <= cta_mask_r;
                            state_r <= LMEM_REQ;
                        end
                    end
                end
                DE_REQ: begin
                    if (de_req_ready) begin
                        codec_active_r <= 1'b1;
                        state_r <= DE_GATHER;
                    end
                end
                DE_GATHER: begin
                    if (feed_error) begin
                        fail_transfer(GMEM_ERROR);
                    end else if (codec_done_r) begin
                        fail_transfer((codec_status_r != '0) ? DE_ERROR : DE_LENGTH);
                    end else if (de_out_valid) begin
                        if (de_out_last != (decoded_r + COUNT_WIDTH'(1) == expected_r)) begin
                            fail_transfer(DE_LENGTH);
                        end else begin
                            data_r[8*elem_offset_r +: 8] <= de_out_data;
                            decoded_r <= decoded_r + COUNT_WIDTH'(1);
                            codec_last_r <= de_out_last;
                            if ({1'b0, elem_offset_r} + 4'd1 == elem_bytes_w) begin
                                elem_offset_r <= '0;
                                pending_r <= cta_mask_r;
                                state_r <= LMEM_REQ;
                            end else begin
                                elem_offset_r <= elem_offset_r + 3'd1;
                            end
                        end
                    end
                end
                LMEM_REQ: begin
                    if (lmem_req_ready) begin
                        state_r <= LMEM_RSP;
                    end
                end
                LMEM_RSP: begin
                    if (lmem_rsp_valid) begin
                        if (lmem_rsp_error) begin
                            fail_transfer(LMEM_ERROR);
                        end else begin
                            committed_r[target_w] <= committed_r[target_w] + COUNT_WIDTH'(elem_bytes_w);
                            pending_r <= pending_r & ~target_bit_w;
                            if (decompress_r && (feed_error || (codec_done_r && codec_status_r != '0))) begin
                                fail_transfer(feed_error ? GMEM_ERROR : DE_ERROR);
                            end else if (pending_r != target_bit_w) begin
                                state_r <= LMEM_REQ;
                            end else if (last_elem_w) begin
                                state_r <= decompress_r ? DE_STATUS : DONE;
                            end else begin
                                lmem_offset_r <= lmem_offset_r + LMEM_ADDR_WIDTH'(elem_bytes_w);
                                index_r <= next_index_w;
                                state_r <= decompress_r ? DE_GATHER : MAP_REQ;
                            end
                        end
                    end
                end
                DE_STATUS: begin
                    if (feed_error) begin
                        fail_transfer(GMEM_ERROR);
                    end else if (codec_done_r) begin
                        if (codec_status_r != '0) begin
                            fail_transfer(DE_ERROR);
                        end else if (!codec_last_r || decoded_r != expected_r || feed_bytes_left != '0) begin
                            fail_transfer(DE_LENGTH);
                        end else if (!feed_active) begin
                            state_r <= DONE;
                        end
                    end
                end
                DE_DRAIN: begin
                    if (!feed_active) begin
                        state_r <= DONE;
                    end
                end
                DONE: begin
                    if (done_ready) begin
                        codec_active_r <= 1'b0;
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
        expect_valid && !expect_ready |=> expect_valid && $stable({expect_tag, expect_cta_mask, expect_bytes}));
    assert property (@(posedge clk) disable iff (reset)
        gmem_req_valid && !gmem_req_ready |=> gmem_req_valid && $stable({gmem_req_addr, gmem_req_size}));
    assert property (@(posedge clk) disable iff (reset)
        lmem_req_valid && !lmem_req_ready |=>
            lmem_req_valid && $stable({lmem_req_cta, lmem_req_addr, lmem_req_size, lmem_req_data}));
    assert property (@(posedge clk) disable iff (reset)
        de_req_valid && !de_req_ready |=>
            de_req_valid && $stable({de_req_codec, de_req_input_bytes, de_req_output_bytes}));
    assert property (@(posedge clk) disable iff (reset)
        done_valid && !done_ready |=>
            done_valid && $stable({done_tag, done_cta_mask, done_status, done_codec_status, done_bytes}));
    assert property (@(posedge clk) disable iff (reset)
        lmem_req_valid |-> (|pending_r) && (|(target_bit_w & cta_mask_r)));
    for (genvar i = 0; i < NUM_CTA; ++i) begin : g_count
        assert property (@(posedge clk) disable iff (reset)
            done_valid && done_status == OK |-> done_bytes[i] == (done_cta_mask[i] ? expected_r : '0));
    end
`endif
endmodule

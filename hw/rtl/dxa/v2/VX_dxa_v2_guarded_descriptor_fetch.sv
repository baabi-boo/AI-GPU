// SPDX-License-Identifier: Apache-2.0
//
// Opt-in LE128 descriptor producer for VX_dxa_v2_guarded_cta_service.
// The caller owns the physical metadata and payload windows and the selected
// CTA endpoint mapping until the actual downstream aggregate completes. The
// two metadata beats must remain immutable until both READs complete. This is
// neither a stock DCR descriptor nor an atomic snapshot of changing memory.
//
// A successful fetch receipt acknowledges the downstream command handshake,
// not its actual transfer, CTA notification, memory visibility or completion.
module VX_dxa_v2_guarded_descriptor_fetch #(
    parameter integer ADDR_WIDTH = 48,
    parameter integer LMEM_ADDR_WIDTH = 18,
    parameter integer DIM_WIDTH = 16,
    parameter integer NUM_CTA = 8,
    parameter integer TAG_WIDTH = 8,
    parameter integer GUARD_TAG_WIDTH = 8,
    parameter integer LMEM_ENDPOINT_ROWS = 128,
    localparam integer COUNT_WIDTH = LMEM_ADDR_WIDTH + 1
) (
    input  wire                                  clk,
    input  wire                                  reset,

    input  wire                                  fetch_valid,
    output wire                                  fetch_ready,
    input  wire [TAG_WIDTH-1:0]                  fetch_tag,
    input  wire [31:0]                           fetch_desc_addr,
    input  wire [31:0]                           fetch_desc_window_base,
    input  wire [31:0]                           fetch_desc_window_end,
    input  wire [31:0]                           fetch_payload_window_base,
    input  wire [31:0]                           fetch_payload_window_end,
    input  wire [LMEM_ADDR_WIDTH-1:0]            fetch_lmem_base,
    input  wire [COUNT_WIDTH-1:0]                fetch_lmem_window_base,
    input  wire [COUNT_WIDTH-1:0]                fetch_lmem_window_end,
    input  wire [NUM_CTA-1:0]                    fetch_cta_mask,

    output wire                                  fetch_rsp_valid,
    input  wire                                  fetch_rsp_ready,
    output wire [TAG_WIDTH-1:0]                  fetch_rsp_tag,
    output wire [2:0]                            fetch_rsp_status,
    output wire [1:0]                            fetch_rsp_meta_beats,
    output wire                                  fetch_rsp_corrected,
    output logic                                 protocol_fault,

    // The full command ABI of the unchanged guarded CTA service.
    output wire                                  dxa_cmd_valid,
    input  wire                                  dxa_cmd_ready,
    output wire [TAG_WIDTH-1:0]                  dxa_cmd_tag,
    output wire [2:0]                            dxa_cmd_rank,
    output wire [1:0]                            dxa_cmd_elem_log2,
    output wire [ADDR_WIDTH-1:0]                 dxa_cmd_source_base,
    output wire [LMEM_ADDR_WIDTH-1:0]            dxa_cmd_lmem_base,
    output wire [4:0][DIM_WIDTH-1:0]             dxa_cmd_shape,
    output wire [4:0][DIM_WIDTH-1:0]             dxa_cmd_extent,
    output wire [4:0][DIM_WIDTH:0]               dxa_cmd_origin,
    output wire [4:0][ADDR_WIDTH-1:0]            dxa_cmd_strides,
    output wire [NUM_CTA-1:0]                    dxa_cmd_cta_mask,
    output wire [COUNT_WIDTH-1:0]                dxa_cmd_expected_bytes,
    output wire [63:0]                           dxa_cmd_oob_fill,
    output wire [1:0]                            dxa_cmd_swizzle,
    output wire                                  dxa_cmd_im2col,
    output wire [DIM_WIDTH-1:0]                  dxa_cmd_batch,
    output wire [1:0][DIM_WIDTH-1:0]             dxa_cmd_step,
    output wire [1:0][DIM_WIDTH-1:0]             dxa_cmd_dilation,
    output wire [1:0][DIM_WIDTH-1:0]             dxa_cmd_pad,
    output wire                                  dxa_cmd_decompress,
    output wire [1:0]                            dxa_cmd_codec,
    output wire [31:0]                           dxa_cmd_input_bytes,

    // Dedicated metadata READ client; the DXA payload uses another client.
    output wire                                  guard_req_valid,
    input  wire                                  guard_req_ready,
    output wire [1:0]                            guard_req_op,
    output wire [24:0]                           guard_req_beat,
    output wire [GUARD_TAG_WIDTH-1:0]            guard_req_tag,
    output wire [511:0]                          guard_req_data,
    output wire [63:0]                           guard_req_strobe,
    input  wire                                  guard_rsp_valid,
    output wire                                  guard_rsp_ready,
    input  wire [1:0]                            guard_rsp_op,
    input  wire [GUARD_TAG_WIDTH-1:0]            guard_rsp_tag,
    input  wire [511:0]                          guard_rsp_data,
    input  wire                                  guard_rsp_corrected,
    input  wire                                  guard_rsp_error
);
    localparam [31:0] HBM_END = 32'h80000000;
    localparam [32:0] LMEM_END = 33'(LMEM_ENDPOINT_ROWS) << 5;
    localparam integer SPAN_WIDTH = 68;
    localparam [1:0] READ = 2'd0;
    localparam [2:0] ACCEPTED = 3'd0,
                     BAD_CONTEXT = 3'd1,
                     META_READ_ERROR = 3'd2,
                     BAD_RECORD = 3'd3,
                     BAD_SPAN = 3'd4,
                     PROTOCOL = 3'd5;

    if (ADDR_WIDTH < 31 || ADDR_WIDTH > 48 || DIM_WIDTH < 1 || DIM_WIDTH > 16
        || LMEM_ADDR_WIDTH < 7 || LMEM_ADDR_WIDTH > 30 || LMEM_ENDPOINT_ROWS < 2
        || LMEM_ENDPOINT_ROWS > (1 << (LMEM_ADDR_WIDTH - 5))
        || (NUM_CTA != 1 && NUM_CTA != 3 && NUM_CTA != 8) || TAG_WIDTH < 1
        || (GUARD_TAG_WIDTH != 7 && GUARD_TAG_WIDTH != 8)) begin : g_bad_geometry
        initial $fatal(1, "VX_dxa_v2_guarded_descriptor_fetch: unsupported geometry");
    end

    typedef enum logic [2:0] {
        IDLE, READ_OFFER, READ_WAIT, CHECK_RECORD, PROVE_SOURCE, COMMAND, RESULT
    } state_t;
    state_t state_q;

    logic [TAG_WIDTH-1:0] tag_q;
    logic [NUM_CTA-1:0] cta_mask_q;
    logic [LMEM_ADDR_WIDTH-1:0] lmem_base_q;
    logic [COUNT_WIDTH-1:0] lmem_window_end_q;
    logic [31:0] payload_window_base_q, payload_window_end_q;
    logic [24:0] first_beat_q;
    logic [GUARD_TAG_WIDTH-1:0] next_read_tag_q, owed_read_tag_q;
    logic [1:0] meta_beats_q;
    logic read_poison_q, upper_q, metadata_corrected_q;
    logic [1023:0] record_q;
    logic [2:0] status_q, proof_axis_q;
    logic [SPAN_WIDTH-1:0] highest_byte_q;

    function automatic logic hbm_window_ok(input logic [31:0] first_byte, end_byte);
        return first_byte[5:0] == '0 && end_byte[5:0] == '0
            && first_byte < end_byte && end_byte <= HBM_END;
    endfunction

    wire [32:0] fetch_record_end = {1'b0, fetch_desc_addr} + 33'd128;
    wire context_ok =
        hbm_window_ok(fetch_desc_window_base, fetch_desc_window_end)
        && hbm_window_ok(fetch_payload_window_base, fetch_payload_window_end)
        && fetch_desc_addr[5:0] == '0 && fetch_desc_addr >= fetch_desc_window_base
        && fetch_record_end <= {1'b0, fetch_desc_window_end}
        && (|fetch_cta_mask)
        && COUNT_WIDTH'(fetch_lmem_base) >= fetch_lmem_window_base
        && COUNT_WIDTH'(fetch_lmem_base) < fetch_lmem_window_end
        && 33'(fetch_lmem_window_end) <= LMEM_END;

    assign fetch_ready = !reset && state_q == IDLE;
    assign fetch_rsp_valid = !reset && state_q == RESULT;
    assign fetch_rsp_tag = tag_q;
    assign fetch_rsp_status = status_q;
    assign fetch_rsp_meta_beats = meta_beats_q;
    assign fetch_rsp_corrected = fetch_rsp_valid && status_q == ACCEPTED && metadata_corrected_q;
    wire fetch_fire = fetch_valid && fetch_ready;

    assign guard_req_valid = !reset && state_q == READ_OFFER;
    assign guard_req_op = READ;
    assign guard_req_beat = first_beat_q + 25'(upper_q);
    assign guard_req_tag = next_read_tag_q;
    assign guard_req_data = '0;
    assign guard_req_strobe = '0;
    assign guard_rsp_ready = !reset;

    wire guard_req_fire = guard_req_valid && guard_req_ready;
    wire guard_rsp_fire = guard_rsp_valid && guard_rsp_ready;
    wire owed_reply = guard_rsp_op == READ && guard_rsp_tag == owed_read_tag_q;
    wire guard_terminal = guard_rsp_fire && state_q == READ_WAIT && owed_reply;
    wire foreign_echo = guard_rsp_fire && !guard_terminal;
    wire invalid_read_error = guard_rsp_error && (guard_rsp_corrected || (|guard_rsp_data));

    // LE128 v1: low byte of the lower physical beat is record byte zero.
    // Offsets are bytes, never a cast of a host/SV aggregate or its padding.
    wire [31:0] magic = record_q[0 +: 32];
    wire [7:0] version = record_q[32 +: 8];
    wire [7:0] raw_rank = record_q[40 +: 8];
    wire [7:0] raw_elem = record_q[48 +: 8];
    wire [7:0] attributes = record_q[56 +: 8];
    wire [63:0] raw_source = record_q[64 +: 64];
    wire [31:0] raw_expected = record_q[752 +: 32];
    wire [15:0] raw_batch = record_q[816 +: 16];
    wire [1:0][15:0] raw_step, raw_dilation, raw_pad;
    wire [4:0][15:0] raw_shape, raw_extent;
    wire [4:0][31:0] raw_origin;
    wire [4:0][47:0] raw_strides;
    for (genvar a = 0; a < 5; ++a) begin : g_axis
        assign raw_shape[a] = record_q[(16 + 2*a)*8 +: 16];
        assign raw_extent[a] = record_q[(26 + 2*a)*8 +: 16];
        assign raw_origin[a] = record_q[(36 + 4*a)*8 +: 32];
        assign raw_strides[a] = record_q[(56 + 6*a)*8 +: 48];
        assign dxa_cmd_shape[a] = DIM_WIDTH'(raw_shape[a]);
        assign dxa_cmd_extent[a] = DIM_WIDTH'(raw_extent[a]);
        assign dxa_cmd_origin[a] = (DIM_WIDTH+1)'(raw_origin[a]);
        assign dxa_cmd_strides[a] = ADDR_WIDTH'(raw_strides[a]);
    end
    for (genvar a = 0; a < 2; ++a) begin : g_image_axis
        assign raw_step[a] = record_q[(104 + 2*a)*8 +: 16];
        assign raw_dilation[a] = record_q[(108 + 2*a)*8 +: 16];
        assign raw_pad[a] = record_q[(112 + 2*a)*8 +: 16];
        assign dxa_cmd_step[a] = DIM_WIDTH'(raw_step[a]);
        assign dxa_cmd_dilation[a] = DIM_WIDTH'(raw_dilation[a]);
        assign dxa_cmd_pad[a] = DIM_WIDTH'(raw_pad[a]);
    end

    assign dxa_cmd_valid = !reset && state_q == COMMAND;
    wire dxa_cmd_fire = dxa_cmd_valid && dxa_cmd_ready;
    assign dxa_cmd_tag = tag_q;
    assign dxa_cmd_rank = raw_rank[2:0];
    assign dxa_cmd_elem_log2 = raw_elem[1:0];
    assign dxa_cmd_source_base = ADDR_WIDTH'(raw_source);
    assign dxa_cmd_lmem_base = lmem_base_q;
    assign dxa_cmd_cta_mask = cta_mask_q;
    assign dxa_cmd_expected_bytes = COUNT_WIDTH'(raw_expected);
    assign dxa_cmd_oob_fill = record_q[688 +: 64];
    assign dxa_cmd_swizzle = attributes[1:0];
    assign dxa_cmd_im2col = attributes[2];
    assign dxa_cmd_decompress = attributes[3];
    assign dxa_cmd_codec = attributes[5:4];
    assign dxa_cmd_input_bytes = record_q[784 +: 32];
    assign dxa_cmd_batch = DIM_WIDTH'(raw_batch);

    // Decode all widths before narrowing the trusted downstream command.
    // Axes outside rank and inactive image controls must be zero. For im2col
    // only axes 0..3 address physical source; axis 4 still has tile extent.
    wire [2:0] physical_rank = dxa_cmd_im2col ? 3'd4 : dxa_cmd_rank;
    logic axes_ok, image_widths_ok;
    always_comb begin
        axes_ok = 1'b1;
        for (integer a = 0; a < 5; ++a) begin
            if (a < int'(raw_rank)) begin
                if (16'(dxa_cmd_shape[a]) != raw_shape[a]
                    || 16'(dxa_cmd_extent[a]) != raw_extent[a] || raw_extent[a] == 0
                    || 32'($signed(dxa_cmd_origin[a])) != raw_origin[a]
                    || 48'(dxa_cmd_strides[a]) != raw_strides[a]
                    || (!dxa_cmd_decompress && a < int'(physical_rank) && raw_shape[a] == 0))
                    axes_ok = 1'b0;
            end else if (|{raw_shape[a], raw_extent[a], raw_origin[a], raw_strides[a]}) begin
                axes_ok = 1'b0;
            end
        end
        image_widths_ok = 16'(dxa_cmd_batch) == raw_batch;
        for (integer a = 0; a < 2; ++a) begin
            if (16'(dxa_cmd_step[a]) != raw_step[a]
                || 16'(dxa_cmd_dilation[a]) != raw_dilation[a]
                || 16'(dxa_cmd_pad[a]) != raw_pad[a])
                image_widths_ok = 1'b0;
        end
    end

    wire attributes_ok = attributes[7:6] == 0
        && (dxa_cmd_decompress
            ? (!dxa_cmd_im2col && dxa_cmd_codec <= 2'd2 && dxa_cmd_input_bytes != 0)
            : (dxa_cmd_codec == 0 && dxa_cmd_input_bytes == 0))
        && (dxa_cmd_im2col
            ? (raw_rank == 8'd5 && raw_step[0] != 0 && raw_step[1] != 0
                && raw_dilation[0] != 0 && raw_dilation[1] != 0)
            : ({raw_batch, raw_step, raw_dilation, raw_pad} == '0));
    wire record_ok = magic == 32'h32415844 && version == 8'd1
        && raw_rank >= 8'd1 && raw_rank <= 8'd5 && raw_elem <= 8'd3
        && record_q[928 +: 96] == '0 && attributes_ok && axes_ok && image_widths_ok
        && 64'(dxa_cmd_source_base) == raw_source
        && 32'(dxa_cmd_expected_bytes) == raw_expected && raw_expected != 0;

    wire [32:0] element_bytes = 33'd1 << dxa_cmd_elem_log2;
    logic [32:0] swizzle_mask;
    always_comb begin
        case (dxa_cmd_swizzle)
            2'd0: swizzle_mask = 33'd0;
            2'd1: swizzle_mask = 33'd31;
            2'd2: swizzle_mask = 33'd63;
            default: swizzle_mask = 33'd127;
        endcase
    end
    // The child checks extent product == expected before any DMA or EXPECT.
    // Swizzle XOR stays within the reserved group; include group padding.
    wire [32:0] reserved_bytes = ({1'b0, raw_expected} + swizzle_mask) & ~swizzle_mask;
    wire [32:0] dst_end = 33'(lmem_base_q) + reserved_bytes;
    wire dst_span_ok = dst_end <= 33'(lmem_window_end_q)
        && (33'(lmem_base_q) & (swizzle_mask | (element_bytes - 33'd1))) == 0;

    wire source_start_ok = raw_source >= 64'(payload_window_base_q)
        && raw_source < 64'(payload_window_end_q);
    wire [SPAN_WIDTH-1:0] payload_limit = SPAN_WIDTH'(payload_window_end_q);
    wire [SPAN_WIDTH-1:0] compressed_end = SPAN_WIDTH'(raw_source) + SPAN_WIDTH'(dxa_cmd_input_bytes);
    // Conservative full physical tensor bound, not a duplicate tile mapper.
    // Only in-bounds coordinates issue READs. All strides are nonnegative;
    // a sequential shared multiplier incorporates one shape/stride each step.
    // An aligned byte window also contains both beats of any legal split.
    wire [15:0] max_index = raw_shape[proof_axis_q] - 16'd1;
    wire [63:0] axis_offset = 64'(max_index) * 64'(raw_strides[proof_axis_q]);
    wire [SPAN_WIDTH-1:0] next_highest_byte = highest_byte_q + SPAN_WIDTH'(axis_offset);
    wire [SPAN_WIDTH-1:0] tensor_end = next_highest_byte + SPAN_WIDTH'(element_bytes);

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            tag_q <= '0;
            cta_mask_q <= '0;
            lmem_base_q <= '0;
            lmem_window_end_q <= '0;
            payload_window_base_q <= '0;
            payload_window_end_q <= '0;
            first_beat_q <= '0;
            next_read_tag_q <= '0;
            owed_read_tag_q <= '0;
            meta_beats_q <= '0;
            read_poison_q <= 1'b0;
            upper_q <= 1'b0;
            metadata_corrected_q <= 1'b0;
            record_q <= '0;
            status_q <= ACCEPTED;
            proof_axis_q <= '0;
            highest_byte_q <= '0;
            protocol_fault <= 1'b0;
        end else begin
            // The real guard delivers a registered response after admission.
            // An early (even coincident), unowned or wrong-type response is
            // never credit. Once a READ is offered it cannot be withdrawn.
            // Equal reused tags cannot authenticate a replay; coordinate reset
            // with the guard and require one genuine registered reply per READ.
            if (foreign_echo) begin
                protocol_fault <= 1'b1;
                if (state_q == READ_OFFER || state_q == READ_WAIT)
                    read_poison_q <= 1'b1;
            end

            case (state_q)
                IDLE: begin
                    if (fetch_fire) begin
                        tag_q <= fetch_tag;
                        cta_mask_q <= fetch_cta_mask;
                        lmem_base_q <= fetch_lmem_base;
                        lmem_window_end_q <= fetch_lmem_window_end;
                        payload_window_base_q <= fetch_payload_window_base;
                        payload_window_end_q <= fetch_payload_window_end;
                        first_beat_q <= fetch_desc_addr[30:6];
                        meta_beats_q <= '0;
                        upper_q <= 1'b0;
                        metadata_corrected_q <= 1'b0;
                        read_poison_q <= context_ok && foreign_echo;
                        if (context_ok) begin
                            state_q <= READ_OFFER;
                        end else begin
                            status_q <= BAD_CONTEXT;
                            state_q <= RESULT;
                        end
                    end
                end
                READ_OFFER: begin
                    if (guard_req_fire) begin
                        owed_read_tag_q <= next_read_tag_q;
                        next_read_tag_q <= next_read_tag_q + 1'b1;
                        state_q <= READ_WAIT;
                    end
                end
                READ_WAIT: begin
                    if (guard_terminal) begin
                        if (read_poison_q || invalid_read_error) begin
                            status_q <= PROTOCOL;
                            protocol_fault <= 1'b1;
                            state_q <= RESULT;
                        end else if (guard_rsp_error) begin
                            status_q <= META_READ_ERROR;
                            state_q <= RESULT;
                        end else begin
                            meta_beats_q <= meta_beats_q + 1'b1;
                            metadata_corrected_q <= metadata_corrected_q || guard_rsp_corrected;
                            if (upper_q) begin
                                record_q[512 +: 512] <= guard_rsp_data;
                                state_q <= CHECK_RECORD;
                            end else begin
                                record_q[0 +: 512] <= guard_rsp_data;
                                upper_q <= 1'b1;
                                state_q <= READ_OFFER;
                            end
                        end
                    end
                end
                CHECK_RECORD: begin
                    if (!record_ok) begin
                        status_q <= BAD_RECORD;
                        state_q <= RESULT;
                    end else if (!dst_span_ok || !source_start_ok
                                 || (dxa_cmd_decompress && compressed_end > payload_limit)) begin
                        status_q <= BAD_SPAN;
                        state_q <= RESULT;
                    end else if (dxa_cmd_decompress) begin
                        state_q <= COMMAND;
                    end else begin
                        highest_byte_q <= SPAN_WIDTH'(raw_source);
                        proof_axis_q <= '0;
                        state_q <= PROVE_SOURCE;
                    end
                end
                PROVE_SOURCE: begin
                    highest_byte_q <= next_highest_byte;
                    if (proof_axis_q + 3'd1 == physical_rank) begin
                        if (tensor_end > payload_limit) begin
                            status_q <= BAD_SPAN;
                            state_q <= RESULT;
                        end else begin
                            state_q <= COMMAND;
                        end
                    end else begin
                        proof_axis_q <= proof_axis_q + 1'b1;
                    end
                end
                COMMAND: begin
                    if (dxa_cmd_fire) begin
                        status_q <= ACCEPTED;
                        state_q <= RESULT;
                    end
                end
                RESULT: begin
                    if (fetch_rsp_valid && fetch_rsp_ready)
                        state_q <= IDLE;
                end
                default: state_q <= IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !guard_req_ready |=> guard_req_valid
        && $stable({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && upper_q |-> meta_beats_q == 2'd1);
    assert property (@(posedge clk) disable iff (reset)
        state_q == READ_WAIT && foreign_echo |=> state_q == READ_WAIT);
    assert property (@(posedge clk) disable iff (reset)
        dxa_cmd_valid |-> meta_beats_q == 2'd2 && !read_poison_q
        && record_ok && dst_span_ok && source_start_ok
        && (dxa_cmd_decompress ? compressed_end <= payload_limit
                               : highest_byte_q + SPAN_WIDTH'(element_bytes) <= payload_limit));
    assert property (@(posedge clk) disable iff (reset)
        dxa_cmd_valid && !dxa_cmd_ready |=> dxa_cmd_valid
        && $stable({dxa_cmd_tag, dxa_cmd_rank, dxa_cmd_elem_log2, dxa_cmd_source_base,
                    dxa_cmd_lmem_base, dxa_cmd_shape, dxa_cmd_extent, dxa_cmd_origin,
                    dxa_cmd_strides, dxa_cmd_cta_mask, dxa_cmd_expected_bytes,
                    dxa_cmd_oob_fill, dxa_cmd_swizzle, dxa_cmd_im2col, dxa_cmd_batch,
                    dxa_cmd_step, dxa_cmd_dilation, dxa_cmd_pad, dxa_cmd_decompress,
                    dxa_cmd_codec, dxa_cmd_input_bytes}));
    assert property (@(posedge clk) disable iff (reset)
        dxa_cmd_fire |=> fetch_rsp_valid && fetch_rsp_status == ACCEPTED);
    assert property (@(posedge clk) disable iff (reset)
        fetch_rsp_valid && !fetch_rsp_ready |=> fetch_rsp_valid
        && $stable({fetch_rsp_tag, fetch_rsp_status, fetch_rsp_meta_beats, fetch_rsp_corrected}));
`endif
endmodule

// SPDX-License-Identifier: Apache-2.0
//
// Opt-in writer for the guarded DXA LE128 descriptor. A dedicated metadata
// allocation must be disjoint from all live payloads and exclusive against
// other writers. Whenever the CTA child accepts, the trusted binder retains
// the payload and CTA allocation through its actual accepted aggregate. A
// rejected fetch starts no child; this publisher does not own that aggregate.
//
// The two full writes are not atomic. An error reports only the clean
// acknowledged prefix, not rollback or the backing state of a failed write.
// The metadata slot stays booked through the accepted matching fetch result;
// the local publication receipt hold additionally prevents any refill.
module VX_dxa_v2_guarded_descriptor_publish #(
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
    input  wire                                  publish_valid,
    output wire                                  publish_ready,
    input  wire [TAG_WIDTH-1:0]                  publish_tag,
    input  wire [31:0]                           publish_desc_addr,
    input  wire [31:0]                           publish_desc_window_base,
    input  wire [31:0]                           publish_desc_window_end,
    input  wire [31:0]                           publish_payload_window_base,
    input  wire [31:0]                           publish_payload_window_end,
    input  wire [LMEM_ADDR_WIDTH-1:0]            publish_lmem_base,
    input  wire [COUNT_WIDTH-1:0]                publish_lmem_window_base,
    input  wire [COUNT_WIDTH-1:0]                publish_lmem_window_end,
    input  wire [NUM_CTA-1:0]                    publish_cta_mask,

    // Naturally sized descriptor fields, not an unchecked record byte port.
    input  wire [2:0]                            publish_rank,
    input  wire [1:0]                            publish_elem_log2,
    input  wire [ADDR_WIDTH-1:0]                 publish_source_base,
    input  wire [4:0][DIM_WIDTH-1:0]             publish_shape,
    input  wire [4:0][DIM_WIDTH-1:0]             publish_extent,
    input  wire [4:0][DIM_WIDTH:0]               publish_origin,
    input  wire [4:0][ADDR_WIDTH-1:0]            publish_strides,
    input  wire [COUNT_WIDTH-1:0]                publish_expected_bytes,
    input  wire [63:0]                           publish_oob_fill,
    input  wire [1:0]                            publish_swizzle,
    input  wire                                  publish_im2col,
    input  wire [DIM_WIDTH-1:0]                  publish_batch,
    input  wire [1:0][DIM_WIDTH-1:0]             publish_step,
    input  wire [1:0][DIM_WIDTH-1:0]             publish_dilation,
    input  wire [1:0][DIM_WIDTH-1:0]             publish_pad,
    input  wire                                  publish_decompress,
    input  wire [1:0]                            publish_codec,
    input  wire [31:0]                           publish_input_bytes,

    output wire                                  publish_rsp_valid,
    input  wire                                  publish_rsp_ready,
    output wire [TAG_WIDTH-1:0]                  publish_rsp_tag,
    output wire [2:0]                            publish_rsp_status,
    output wire [7:0]                            publish_rsp_committed_bytes,
    output wire                                  publish_rsp_fetch_valid,
    output wire [2:0]                            publish_rsp_fetch_status,
    output wire [1:0]                            publish_rsp_fetch_meta_beats,
    output wire                                  publish_rsp_fetch_corrected,
    output logic                                 protocol_fault,

    // Exclusive, direct binding to the unchanged guarded descriptor fetcher.
    output wire                                  fetch_valid,
    input  wire                                  fetch_ready,
    output wire [TAG_WIDTH-1:0]                  fetch_tag,
    output wire [31:0]                           fetch_desc_addr,
    output wire [31:0]                           fetch_desc_window_base,
    output wire [31:0]                           fetch_desc_window_end,
    output wire [31:0]                           fetch_payload_window_base,
    output wire [31:0]                           fetch_payload_window_end,
    output wire [LMEM_ADDR_WIDTH-1:0]            fetch_lmem_base,
    output wire [COUNT_WIDTH-1:0]                fetch_lmem_window_base,
    output wire [COUNT_WIDTH-1:0]                fetch_lmem_window_end,
    output wire [NUM_CTA-1:0]                    fetch_cta_mask,
    input  wire                                  fetch_rsp_valid,
    output wire                                  fetch_rsp_ready,
    input  wire [TAG_WIDTH-1:0]                  fetch_rsp_tag,
    input  wire [2:0]                            fetch_rsp_status,
    input  wire [1:0]                            fetch_rsp_meta_beats,
    input  wire                                  fetch_rsp_corrected,

    // Metadata WRITE client only; fetch and payload use other guard clients.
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
    localparam [1:0] WRITE = 2'd1;

    // SUCCESS means the fetched command was accepted by the actual CTA child.
    // A semantic DXA validation, transfer, CTA delivery or aggregate can still
    // fail later; those outcomes remain on the unchanged child's endpoints.
    localparam [2:0] SUCCESS = 3'd0, BAD_CONTEXT = 3'd1, BAD_FIELDS = 3'd2,
                     WRITE_ERROR = 3'd3, FETCH_REJECTED = 3'd4, PROTOCOL = 3'd5;
    localparam [2:0] FETCH_ACCEPTED = 3'd0, FETCH_BAD_CONTEXT = 3'd1,
                     FETCH_META_READ_ERROR = 3'd2, FETCH_BAD_RECORD = 3'd3,
                     FETCH_BAD_SPAN = 3'd4, FETCH_PROTOCOL = 3'd5;

    if (ADDR_WIDTH < 32 || ADDR_WIDTH > 48 || DIM_WIDTH < 1 || DIM_WIDTH > 16
        || LMEM_ADDR_WIDTH < 7 || LMEM_ADDR_WIDTH > 30 || LMEM_ENDPOINT_ROWS < 2
        || LMEM_ENDPOINT_ROWS > (1 << (LMEM_ADDR_WIDTH - 5))
        || (NUM_CTA != 1 && NUM_CTA != 3 && NUM_CTA != 8) || TAG_WIDTH < 1
        || (GUARD_TAG_WIDTH != 7 && GUARD_TAG_WIDTH != 8)) begin : g_bad_geometry
        initial $fatal(1, "VX_dxa_v2_guarded_descriptor_publish: unsupported geometry");
    end

    typedef enum logic [2:0] {
        IDLE, WRITE_OFFER, WRITE_WAIT, FETCH_OFFER, FETCH_WAIT, RESULT
    } state_t;
    state_t state_q;

    logic [TAG_WIDTH-1:0] tag_q;
    logic [31:0] desc_addr_q, desc_window_base_q, desc_window_end_q;
    logic [31:0] payload_window_base_q, payload_window_end_q;
    logic [LMEM_ADDR_WIDTH-1:0] lmem_base_q;
    logic [COUNT_WIDTH-1:0] lmem_window_base_q, lmem_window_end_q;
    logic [NUM_CTA-1:0] cta_mask_q;

    logic [1023:0] record_q, encoded_record;
    logic [GUARD_TAG_WIDTH-1:0] next_write_tag_q, owed_write_tag_q;
    logic upper_q, write_poison_q, fetch_poison_q;
    logic [7:0] committed_bytes_q;
    logic [2:0] status_q;
    logic fetch_seen_q, fetch_corrected_q;
    logic [2:0] fetch_status_q;
    logic [1:0] fetch_meta_beats_q;

    function automatic logic hbm_window_ok(input logic [31:0] first_byte, end_byte);
        return first_byte[5:0] == '0 && end_byte[5:0] == '0
            && first_byte < end_byte && end_byte <= HBM_END;
    endfunction

    wire [32:0] slot_end = {1'b0, publish_desc_addr} + 33'd128;
    wire slot_disjoint = slot_end <= {1'b0, publish_payload_window_base}
        || publish_desc_addr >= publish_payload_window_end;
    wire context_ok = hbm_window_ok(publish_desc_window_base, publish_desc_window_end)
        && hbm_window_ok(publish_payload_window_base, publish_payload_window_end)
        && publish_desc_addr[5:0] == '0 && publish_desc_addr >= publish_desc_window_base
        && slot_end <= {1'b0, publish_desc_window_end} && slot_disjoint
        && (|publish_cta_mask)
        && COUNT_WIDTH'(publish_lmem_base) >= publish_lmem_window_base
        && COUNT_WIDTH'(publish_lmem_base) < publish_lmem_window_end
        && 33'(publish_lmem_window_end) <= LMEM_END;

    logic active_axes_ok;
    always_comb begin
        active_axes_ok = 1'b1;
        for (integer a = 0; a < 5; ++a) begin
            if (a < int'(publish_rank)) begin
                if (publish_extent[a] == 0
                    || (!publish_decompress && (!publish_im2col || a < 4) && publish_shape[a] == 0))
                    active_axes_ok = 1'b0;
            end
        end
    end
    wire fields_ok = publish_rank >= 3'd1 && publish_rank <= 3'd5
        && active_axes_ok && publish_expected_bytes != 0
        && (!publish_decompress || (publish_codec <= 2'd2 && publish_input_bytes != 0))
        && (!publish_im2col || (!publish_decompress && publish_rank == 3'd5
            && publish_step[0] != 0 && publish_step[1] != 0
            && publish_dilation[0] != 0 && publish_dilation[1] != 0));

    // LE128 v1, exactly the frozen fetcher's byte map. Reserved fields,
    // nonexistent axes and inactive mode fields are canonical zero. Coordinate
    // origins sign-extend to i32; no host/SV aggregate layout is serialized.
    // Full physical tensor and swizzled destination bounds remain the actual
    // fetcher's checks. It alone can offer the child command after revalidation.
    always_comb begin
        encoded_record = '0;
        encoded_record[0 +: 32] = 32'h32415844;
        encoded_record[32 +: 8] = 8'd1;
        encoded_record[40 +: 8] = 8'(publish_rank);
        encoded_record[48 +: 8] = 8'(publish_elem_log2);
        encoded_record[56 +: 8] = {
            2'b00, (publish_decompress ? publish_codec : 2'b00),
            publish_decompress, publish_im2col, publish_swizzle
        };
        encoded_record[64 +: 64] = 64'(publish_source_base);
        for (integer a = 0; a < 5; ++a) begin
            if (a < int'(publish_rank)) begin
                encoded_record[(16 + 2*a)*8 +: 16] = 16'(publish_shape[a]);
                encoded_record[(26 + 2*a)*8 +: 16] = 16'(publish_extent[a]);
                encoded_record[(36 + 4*a)*8 +: 32] = 32'($signed(publish_origin[a]));
                encoded_record[(56 + 6*a)*8 +: 48] = 48'(publish_strides[a]);
            end
        end
        encoded_record[688 +: 64] = publish_oob_fill;
        encoded_record[752 +: 32] = 32'(publish_expected_bytes);
        if (publish_decompress)
            encoded_record[784 +: 32] = publish_input_bytes;
        if (publish_im2col) begin
            encoded_record[816 +: 16] = 16'(publish_batch);
            for (integer a = 0; a < 2; ++a) begin
                encoded_record[(104 + 2*a)*8 +: 16] = 16'(publish_step[a]);
                encoded_record[(108 + 2*a)*8 +: 16] = 16'(publish_dilation[a]);
                encoded_record[(112 + 2*a)*8 +: 16] = 16'(publish_pad[a]);
            end
        end
    end

    assign publish_ready = !reset && state_q == IDLE;
    wire publish_fire = publish_valid && publish_ready;
    assign publish_rsp_valid = !reset && state_q == RESULT;
    assign publish_rsp_tag = tag_q;
    assign publish_rsp_status = status_q;
    assign publish_rsp_committed_bytes = committed_bytes_q;
    assign publish_rsp_fetch_valid = publish_rsp_valid && fetch_seen_q;
    assign publish_rsp_fetch_status = fetch_status_q;
    assign publish_rsp_fetch_meta_beats = fetch_meta_beats_q;
    assign publish_rsp_fetch_corrected = publish_rsp_fetch_valid && fetch_corrected_q;

    assign guard_req_valid = !reset && state_q == WRITE_OFFER;
    assign guard_req_op = WRITE;
    assign guard_req_beat = desc_addr_q[30:6] + 25'(upper_q);
    assign guard_req_tag = next_write_tag_q;
    assign guard_req_data = upper_q ? record_q[512 +: 512] : record_q[0 +: 512];
    assign guard_req_strobe = '1;
    assign guard_rsp_ready = !reset;
    wire guard_req_fire = guard_req_valid && guard_req_ready;
    wire guard_rsp_fire = guard_rsp_valid && guard_rsp_ready;
    // A full-strobe WRITE uses no RMW path and returns neither data nor a
    // correction indication, even when the matched terminal reports error.
    wire write_shape_ok = !guard_rsp_corrected && guard_rsp_data == '0;
    wire guard_terminal = guard_rsp_fire && state_q == WRITE_WAIT
        && guard_rsp_op == WRITE && guard_rsp_tag == owed_write_tag_q && write_shape_ok;
    wire foreign_write = guard_rsp_fire && !guard_terminal;

    assign fetch_valid = !reset && state_q == FETCH_OFFER;
    assign fetch_tag = tag_q;
    assign fetch_desc_addr = desc_addr_q;
    assign fetch_desc_window_base = desc_window_base_q;
    assign fetch_desc_window_end = desc_window_end_q;
    assign fetch_payload_window_base = payload_window_base_q;
    assign fetch_payload_window_end = payload_window_end_q;
    assign fetch_lmem_base = lmem_base_q;
    assign fetch_lmem_window_base = lmem_window_base_q;
    assign fetch_lmem_window_end = lmem_window_end_q;
    assign fetch_cta_mask = cta_mask_q;
    assign fetch_rsp_ready = !reset;
    wire fetch_fire = fetch_valid && fetch_ready;
    wire fetch_rsp_fire = fetch_rsp_valid && fetch_rsp_ready;
    logic fetch_shape_ok;
    always_comb begin
        case (fetch_rsp_status)
            FETCH_ACCEPTED: fetch_shape_ok = fetch_rsp_meta_beats == 2'd2;
            FETCH_BAD_CONTEXT: fetch_shape_ok = fetch_rsp_meta_beats == 2'd0 && !fetch_rsp_corrected;
            FETCH_META_READ_ERROR, FETCH_PROTOCOL:
                fetch_shape_ok = fetch_rsp_meta_beats <= 2'd1 && !fetch_rsp_corrected;
            FETCH_BAD_RECORD, FETCH_BAD_SPAN:
                fetch_shape_ok = fetch_rsp_meta_beats == 2'd2 && !fetch_rsp_corrected;
            default: fetch_shape_ok = 1'b0;
        endcase
    end
    wire fetch_terminal = fetch_rsp_fire && state_q == FETCH_WAIT
        && fetch_rsp_tag == tag_q && fetch_shape_ok;
    wire foreign_fetch = fetch_rsp_fire && !fetch_terminal;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            tag_q <= '0;
            desc_addr_q <= '0;
            desc_window_base_q <= '0;
            desc_window_end_q <= '0;
            payload_window_base_q <= '0;
            payload_window_end_q <= '0;
            lmem_base_q <= '0;
            lmem_window_base_q <= '0;
            lmem_window_end_q <= '0;
            cta_mask_q <= '0;
            record_q <= '0;
            next_write_tag_q <= '0;
            owed_write_tag_q <= '0;
            upper_q <= 1'b0;
            write_poison_q <= 1'b0;
            fetch_poison_q <= 1'b0;
            committed_bytes_q <= '0;
            status_q <= SUCCESS;
            fetch_seen_q <= 1'b0;
            fetch_status_q <= FETCH_ACCEPTED;
            fetch_meta_beats_q <= '0;
            fetch_corrected_q <= 1'b0;
            protocol_fault <= 1'b0;
        end else begin
            // Both consumers' ordinary receipts are registered after actual
            // admission. Early, malformed or foreign echoes are diagnostics,
            // not credit. Preserve an offered request and drain its actual
            // debt. If a producer never supplies a truthful terminal, the slot
            // remains booked until coordinated reset; no timeout or retry.
            // The finite tag is not an epoch or protection from equal replay.
            if (foreign_write || foreign_fetch)
                protocol_fault <= 1'b1;
            if (foreign_write && (state_q == WRITE_OFFER || state_q == WRITE_WAIT))
                write_poison_q <= 1'b1;
            if (foreign_fetch && (state_q == FETCH_OFFER || state_q == FETCH_WAIT))
                fetch_poison_q <= 1'b1;

            case (state_q)
                IDLE: begin
                    if (publish_fire) begin
                        tag_q <= publish_tag;
                        upper_q <= 1'b0;
                        write_poison_q <= 1'b0;
                        fetch_poison_q <= 1'b0;
                        committed_bytes_q <= '0;
                        fetch_seen_q <= 1'b0;
                        fetch_status_q <= FETCH_ACCEPTED;
                        fetch_meta_beats_q <= '0;
                        fetch_corrected_q <= 1'b0;
                        if (!context_ok) begin
                            status_q <= BAD_CONTEXT;
                            state_q <= RESULT;
                        end else if (!fields_ok) begin
                            status_q <= BAD_FIELDS;
                            state_q <= RESULT;
                        end else begin
                            desc_addr_q <= publish_desc_addr;
                            desc_window_base_q <= publish_desc_window_base;
                            desc_window_end_q <= publish_desc_window_end;
                            payload_window_base_q <= publish_payload_window_base;
                            payload_window_end_q <= publish_payload_window_end;
                            lmem_base_q <= publish_lmem_base;
                            lmem_window_base_q <= publish_lmem_window_base;
                            lmem_window_end_q <= publish_lmem_window_end;
                            cta_mask_q <= publish_cta_mask;
                            record_q <= encoded_record;
                            write_poison_q <= foreign_write;
                            state_q <= WRITE_OFFER;
                        end
                    end
                end
                WRITE_OFFER: begin
                    if (guard_req_fire) begin
                        owed_write_tag_q <= next_write_tag_q;
                        next_write_tag_q <= next_write_tag_q + 1'b1;
                        state_q <= WRITE_WAIT;
                    end
                end
                WRITE_WAIT: begin
                    if (guard_terminal) begin
                        if (write_poison_q) begin
                            status_q <= PROTOCOL;
                            state_q <= RESULT;
                        end else if (guard_rsp_error) begin
                            status_q <= WRITE_ERROR;
                            state_q <= RESULT;
                        end else if (upper_q) begin
                            committed_bytes_q <= 8'd128;
                            fetch_poison_q <= foreign_fetch;
                            state_q <= FETCH_OFFER;
                        end else begin
                            committed_bytes_q <= 8'd64;
                            upper_q <= 1'b1;
                            state_q <= WRITE_OFFER;
                        end
                    end
                end
                FETCH_OFFER: begin
                    if (fetch_fire)
                        state_q <= FETCH_WAIT;
                end
                FETCH_WAIT: begin
                    if (fetch_terminal) begin
                        fetch_seen_q <= 1'b1;
                        fetch_status_q <= fetch_rsp_status;
                        fetch_meta_beats_q <= fetch_rsp_meta_beats;
                        fetch_corrected_q <= fetch_rsp_corrected;
                        // A real fetch terminal is diagnostic even if already
                        // poisoned. This error never cancels an admitted child.
                        status_q <= fetch_poison_q ? PROTOCOL
                                  : (fetch_rsp_status == FETCH_ACCEPTED ? SUCCESS : FETCH_REJECTED);
                        state_q <= RESULT;
                    end
                end
                RESULT: begin
                    if (publish_rsp_valid && publish_rsp_ready)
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
        guard_req_valid && upper_q |-> committed_bytes_q == 8'd64);
    assert property (@(posedge clk) disable iff (reset)
        state_q == WRITE_WAIT && foreign_write |=> state_q == WRITE_WAIT);
    assert property (@(posedge clk) disable iff (reset)
        fetch_valid |-> committed_bytes_q == 8'd128 && !write_poison_q);
    assert property (@(posedge clk) disable iff (reset)
        fetch_valid && !fetch_ready |=> fetch_valid
        && $stable({fetch_tag, fetch_desc_addr, fetch_desc_window_base, fetch_desc_window_end,
                    fetch_payload_window_base, fetch_payload_window_end, fetch_lmem_base,
                    fetch_lmem_window_base, fetch_lmem_window_end, fetch_cta_mask}));
    assert property (@(posedge clk) disable iff (reset)
        state_q == FETCH_WAIT && foreign_fetch |=> state_q == FETCH_WAIT);
    assert property (@(posedge clk) disable iff (reset)
        fetch_terminal |=> publish_rsp_valid && publish_rsp_fetch_valid);
    assert property (@(posedge clk) disable iff (reset)
        publish_rsp_valid && publish_rsp_status == SUCCESS
        |-> publish_rsp_fetch_valid && publish_rsp_fetch_status == FETCH_ACCEPTED
        && publish_rsp_fetch_meta_beats == 2'd2 && publish_rsp_committed_bytes == 8'd128);
    assert property (@(posedge clk) disable iff (reset)
        publish_rsp_valid && !publish_rsp_ready |=> publish_rsp_valid
        && $stable({publish_rsp_tag, publish_rsp_status, publish_rsp_committed_bytes,
                    publish_rsp_fetch_valid, publish_rsp_fetch_status,
                    publish_rsp_fetch_meta_beats, publish_rsp_fetch_corrected}));
`endif
endmodule

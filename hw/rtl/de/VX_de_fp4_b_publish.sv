// SPDX-License-Identifier: Apache-2.0
//
// Publication boundary for one private AF4S B job. The default remains
// N16 / logical K64. An opt-in build supports the bounded layout-v1 shapes.
// Raw scales remain private and are never the B metadata address.
module VX_de_fp4_b_publish #(
    parameter integer NATIVE_ADDR_BITS = 25,
    parameter integer CLIENT_TAG_BITS = 8,
    parameter integer JOB_TAG_BITS = 8,
    parameter bit     ENABLE_MULTI_SHAPE = 1'b0,
    localparam integer ADDR_BITS = NATIVE_ADDR_BITS + 6
) (
    input  wire                        clk,
    input  wire                        reset,

    input  wire                        cmd_valid,
    output wire                        cmd_ready,
    input  wire [JOB_TAG_BITS-1:0]     cmd_tag,
    input  wire [15:0]                 cmd_n_columns,
    input  wire [15:0]                 cmd_logical_k,
    input  wire [ADDR_BITS-1:0]        cmd_source_base,
    input  wire [31:0]                 cmd_input_bytes,
    input  wire [ADDR_BITS-1:0]        cmd_b_base,
    input  wire [31:0]                 cmd_b_capacity,
    input  wire [ADDR_BITS-1:0]        cmd_raw_scale_base,
    input  wire [31:0]                 cmd_raw_scale_capacity,
    input  wire [ADDR_BITS-1:0]        cmd_mx_b_base,
    input  wire [31:0]                 cmd_mx_b_capacity,

    output wire                        rsp_valid,
    input  wire                        rsp_ready,
    output wire [JOB_TAG_BITS-1:0]     rsp_tag,
    output wire [3:0]                  rsp_error,
    output wire                        rsp_publish,
    output wire [7:0]                  rsp_layout_version,
    output wire [ADDR_BITS-1:0]        rsp_b_base,
    output wire [31:0]                 rsp_b_bytes,
    output wire [ADDR_BITS-1:0]        rsp_mx_b_base,
    output wire [31:0]                 rsp_mx_b_bytes,
    output wire                        rsp_read_corrected,

    // Clients 0:2 are frame, B weights, and raw-scale puts. Client 3
    // reads the committed raw scales; client 4 writes packed metadata.
    // Connect every port to the same common physical beat guard.
    output wire [4:0]                  guard_req_valid,
    input  wire [4:0]                  guard_req_ready,
    output wire [1:0]                  guard_req_op [5],
    output wire [NATIVE_ADDR_BITS-1:0] guard_req_beat [5],
    output wire [CLIENT_TAG_BITS-1:0]  guard_req_tag [5],
    output wire [511:0]                guard_req_data [5],
    output wire [63:0]                 guard_req_strobe [5],
    input  wire [4:0]                  guard_rsp_valid,
    output wire [4:0]                  guard_rsp_ready,
    input  wire [1:0]                  guard_rsp_op [5],
    input  wire [CLIENT_TAG_BITS-1:0]  guard_rsp_tag [5],
    input  wire [511:0]                guard_rsp_data [5],
    input  wire [4:0]                  guard_rsp_corrected,
    input  wire [4:0]                  guard_rsp_error
);
    localparam [1:0] GUARD_READ = 0, GUARD_WRITE = 1;
    localparam [3:0] OK = 0, BAD_DESCRIPTOR = 3, BAD_PROFILE = 9, BAD_SPANS = 10,
                     BAD_STAGE_RECEIPT = 11, RAW_READ_ERROR = 12, META_WRITE_ERROR = 13;
    localparam integer RAW_PORT = 3, META_PORT = 4;
    localparam [CLIENT_TAG_BITS-1:0] RAW_READ_TAG = CLIENT_TAG_BITS'(8'hd1);
    localparam integer MAX_BLOCKS = ENABLE_MULTI_SHAPE ? 1024 : 32;
    localparam integer COUNT_BITS = $clog2(MAX_BLOCKS + 1);
    localparam integer TILE_BITS = $clog2(MAX_BLOCKS / 8);
    // A multi-shape job can issue 128 puts; reserve distinct tags even
    // at this maximum. The fixed profile keeps its original tag minimum.
    localparam bit TAGS_OK = !ENABLE_MULTI_SHAPE || CLIENT_TAG_BITS >= 7;
    localparam integer WIDE = (ADDR_BITS > 32 ? ADDR_BITS : 32) + 1;
    localparam [WIDE-1:0] APERTURE_END = WIDE'(1) << ADDR_BITS;

    function automatic logic overlaps(input logic [WIDE-1:0] lo0, end0, lo1, end1);
        overlaps = lo0 < end1 && lo1 < end0;
    endfunction
    wire [15:0] cmd_blocks;
    wire profile_ok;
    wire [7:0] job_k_blocks;
    wire [COUNT_BITS-1:0] job_blocks;
    wire take_cmd;
    if (ENABLE_MULTI_SHAPE) begin : g_shape
        wire [10:0] k_blocks = cmd_logical_k[15:5];
        // Full unsigned product: 16 x 11 bits. Check BEFORE narrowing,
        // including values that would alias a valid count after truncation.
        wire [26:0] block_product = 27'(cmd_n_columns) * 27'(k_blocks);
        assign profile_ok = cmd_n_columns != 0 && cmd_n_columns[2:0] == 0
                         && k_blocks != 0 && cmd_logical_k[4:0] == 0
                         && block_product <= 27'(MAX_BLOCKS);
        assign cmd_blocks = profile_ok ? 16'(block_product) : '0;
        reg [COUNT_BITS-1:0] blocks_q;
        reg [7:0] k_blocks_q;
        assign job_blocks = blocks_q;
        assign job_k_blocks = k_blocks_q;
        always_ff @(posedge clk) begin
            if (reset) begin
                blocks_q <= '0;
                k_blocks_q <= '0;
            end else if (take_cmd) begin
                blocks_q <= COUNT_BITS'(cmd_blocks);
                k_blocks_q <= profile_ok ? 8'(k_blocks) : '0;
            end
        end
    end else begin : g_fixed_shape
        assign profile_ok = cmd_n_columns == 16'd16 && cmd_logical_k == 16'd64;
        assign cmd_blocks = 16'd32;
        assign job_blocks = COUNT_BITS'(32);
        assign job_k_blocks = 8'd2;
    end
    wire [31:0] cmd_raw_bytes = 32'(cmd_blocks);
    wire [31:0] cmd_b_bytes = cmd_raw_bytes << 4, cmd_mx_bytes = cmd_raw_bytes << 2;
    wire [31:0] job_raw_bytes = 32'(job_blocks);
    wire [31:0] job_b_bytes = job_raw_bytes << 4, job_mx_bytes = job_raw_bytes << 2;
    wire [31:0] frame_min_bytes = 32'd8 + (cmd_raw_bytes << 1);
    wire [31:0] frame_max_bytes = frame_min_bytes + cmd_b_bytes;
    wire [WIDE-1:0] source_lo = WIDE'(cmd_source_base), b_lo = WIDE'(cmd_b_base);
    wire [WIDE-1:0] raw_lo = WIDE'(cmd_raw_scale_base), mx_lo = WIDE'(cmd_mx_b_base);
    wire [WIDE-1:0] source_end = source_lo + WIDE'(cmd_input_bytes), b_end = b_lo + WIDE'(cmd_b_bytes);
    wire [WIDE-1:0] raw_end = raw_lo + WIDE'(cmd_raw_bytes), mx_end = mx_lo + WIDE'(cmd_mx_bytes);
    wire frame_span_ok = cmd_input_bytes >= frame_min_bytes && cmd_input_bytes <= frame_max_bytes;
    wire spans_ok = cmd_b_base[3:0] == 0 && cmd_mx_b_base[4:0] == 0
                 && cmd_b_capacity >= cmd_b_bytes && cmd_raw_scale_capacity >= cmd_raw_bytes
                 && cmd_mx_b_capacity >= cmd_mx_bytes
                 && source_end <= APERTURE_END && b_end <= APERTURE_END
                 && raw_end <= APERTURE_END && mx_end <= APERTURE_END
                 && !overlaps(source_lo, source_end, b_lo, b_end)
                 && !overlaps(source_lo, source_end, raw_lo, raw_end)
                 && !overlaps(source_lo, source_end, mx_lo, mx_end)
                 && !overlaps(b_lo, b_end, raw_lo, raw_end)
                 && !overlaps(b_lo, b_end, mx_lo, mx_end)
                 && !overlaps(raw_lo, raw_end, mx_lo, mx_end);
    wire [3:0] preflight = !profile_ok ? BAD_PROFILE : !frame_span_ok ? BAD_DESCRIPTOR
                         : !spans_ok ? BAD_SPANS : OK;

    typedef enum logic [2:0] {IDLE, STAGING, RAW_START, RAW_COLLECT, META_SEND, META_WAIT, RESPONSE, META_PREP} state_t;
    state_t state_q;
    reg [JOB_TAG_BITS-1:0] job_tag_q;
    reg [ADDR_BITS-1:0] b_base_q, raw_base_q, mx_b_base_q;
    reg [3:0] error_q;
    reg corrected_q, raw_suspect_q, meta_suspect_q;

    wire stage_cmd_ready, stage_rsp_valid, stage_corrected;
    wire [3:0] stage_error;
    wire [15:0] stage_blocks;
    wire [31:0] stage_b_bytes, stage_raw_bytes;
    wire stage_rsp_ready = !reset && state_q == STAGING;
    wire stage_counts_ok = stage_blocks == 16'(job_blocks)
                        && stage_b_bytes == job_b_bytes && stage_raw_bytes == job_raw_bytes;

    wire raw_active, raw_error, raw_valid;
    wire [7:0] raw_byte;
    wire [31:0] unused_raw_bytes_left;
    wire raw_request, raw_request_ready, raw_response, raw_response_ready, raw_response_corrected, raw_response_error;
    wire [ADDR_BITS-1:0] raw_request_address;
    wire [1:0] raw_request_size;
    wire [63:0] raw_response_data;

    assign cmd_ready = !reset && TAGS_OK && state_q == IDLE && stage_cmd_ready && !raw_active;
    assign take_cmd = cmd_valid && cmd_ready;
    wire launch_stage = take_cmd && preflight == OK;
    assign rsp_valid = !reset && state_q == RESPONSE;
    assign rsp_error = rsp_valid ? error_q : OK;
    assign rsp_tag = rsp_valid ? job_tag_q : '0;
    assign rsp_publish = rsp_valid && error_q == OK;
    assign rsp_layout_version = rsp_publish ? 8'd1 : '0;
    assign rsp_b_base = rsp_publish ? b_base_q : '0;
    assign rsp_b_bytes = rsp_publish ? job_b_bytes : '0;
    assign rsp_mx_b_base = rsp_publish ? mx_b_base_q : '0;
    assign rsp_mx_b_bytes = rsp_publish ? job_mx_bytes : '0;
    assign rsp_read_corrected = rsp_publish && corrected_q;

    VX_de_fp4_native_stage #(
        .NATIVE_ADDR_BITS(NATIVE_ADDR_BITS), .NATIVE_DATA_BITS(512), .CLIENT_TAG_BITS(CLIENT_TAG_BITS), .MAX_BLOCKS(MAX_BLOCKS)
    ) u_stage (
        .clk, .reset, .cmd_valid(launch_stage), .cmd_ready(stage_cmd_ready),
        .cmd_source_base, .cmd_input_bytes, .cmd_blocks,
        .cmd_weight_base(cmd_b_base), .cmd_scale_base(cmd_raw_scale_base),
        .rsp_valid(stage_rsp_valid), .rsp_ready(stage_rsp_ready), .rsp_error(stage_error),
        .rsp_blocks(stage_blocks), .rsp_weight_bytes(stage_b_bytes), .rsp_scale_bytes(stage_raw_bytes),
        .rsp_source_corrected(stage_corrected),
        .guard_req_valid(guard_req_valid[2:0]), .guard_req_ready(guard_req_ready[2:0]),
        .guard_req_op(guard_req_op[0:2]), .guard_req_beat(guard_req_beat[0:2]),
        .guard_req_tag(guard_req_tag[0:2]), .guard_req_data(guard_req_data[0:2]), .guard_req_strobe(guard_req_strobe[0:2]),
        .guard_rsp_valid(guard_rsp_valid[2:0]), .guard_rsp_ready(guard_rsp_ready[2:0]),
        .guard_rsp_op(guard_rsp_op[0:2]), .guard_rsp_tag(guard_rsp_tag[0:2]),
        .guard_rsp_data(guard_rsp_data[0:2]), .guard_rsp_corrected(guard_rsp_corrected[2:0]),
        .guard_rsp_error(guard_rsp_error[2:0])
    );

    reg [COUNT_BITS-1:0] raw_count_q;
    wire raw_ready = state_q == RAW_COLLECT && raw_count_q < job_blocks;
    wire raw_fire = !reset && raw_ready && raw_valid && raw_active && !raw_error;
    wire last_raw = raw_fire && raw_count_q + COUNT_BITS'(1) == job_blocks;
    VX_dxa_v2_de_feed #(.ADDR_WIDTH(ADDR_BITS)) u_scale_feed (
        .clk, .reset, .start(!reset && state_q == RAW_START), .stop(1'b0),
        .base_addr(raw_base_q), .input_bytes(job_raw_bytes),
        .active(raw_active), .error(raw_error), .bytes_left(unused_raw_bytes_left),
        .mem_req_valid(raw_request), .mem_req_ready(raw_request_ready),
        .mem_req_addr(raw_request_address), .mem_req_size(raw_request_size),
        .mem_rsp_valid(raw_response), .mem_rsp_ready(raw_response_ready), .mem_rsp_data(raw_response_data),
        .mem_rsp_error(raw_response_error), .de_in_valid(raw_valid), .de_in_ready(raw_ready), .de_in_data(raw_byte)
    );

    // Quarantine a wrong op/tag without retiring the accepted raw read.
    // The conforming response, if it arrives, drains it as an error.
    wire raw_echo = guard_rsp_op[RAW_PORT] == GUARD_READ && guard_rsp_tag[RAW_PORT] == RAW_READ_TAG;
    wire raw_wrong = guard_rsp_valid[RAW_PORT] && guard_rsp_ready[RAW_PORT] && !raw_echo;
    assign guard_req_op[RAW_PORT] = GUARD_READ;
    assign guard_req_data[RAW_PORT] = '0;
    assign guard_req_strobe[RAW_PORT] = '0;
    VX_dxa_v2_hbm_read #(
        .ADDR_WIDTH(ADDR_BITS), .HBM_ADDR_WIDTH(NATIVE_ADDR_BITS), .HBM_DATA_BITS(512),
        .HBM_TAG_WIDTH(CLIENT_TAG_BITS), .READ_TAG(RAW_READ_TAG)
    ) u_scale_read (
        .clk, .reset, .dxa_req_valid(raw_request), .dxa_req_ready(raw_request_ready),
        .dxa_req_addr(raw_request_address), .dxa_req_size(raw_request_size),
        .dxa_rsp_valid(raw_response), .dxa_rsp_ready(raw_response_ready), .dxa_rsp_data(raw_response_data),
        .dxa_rsp_corrected(raw_response_corrected), .dxa_rsp_error(raw_response_error),
        .hbm_req_valid(guard_req_valid[RAW_PORT]), .hbm_req_ready(guard_req_ready[RAW_PORT]),
        .hbm_req_addr(guard_req_beat[RAW_PORT]), .hbm_req_tag(guard_req_tag[RAW_PORT]),
        .hbm_rsp_valid(guard_rsp_valid[RAW_PORT] && raw_echo), .hbm_rsp_ready(guard_rsp_ready[RAW_PORT]),
        .hbm_rsp_write(1'b0), .hbm_rsp_tag(guard_rsp_tag[RAW_PORT]),
        .hbm_rsp_data(guard_rsp_data[RAW_PORT]), .hbm_rsp_corrected(guard_rsp_corrected[RAW_PORT]),
        .hbm_rsp_error(guard_rsp_error[RAW_PORT] || raw_suspect_q)
    );

    reg [TILE_BITS-1:0] metadata_tile_q;
    wire final_tile = 8'(metadata_tile_q) + 8'd1 == 8'(job_blocks >> 3);
    reg [CLIENT_TAG_BITS-1:0] metadata_tag_q;
    // Runtime range and alignment were checked before any access.
    wire [NATIVE_ADDR_BITS:0] tile_half_beat = mx_b_base_q[ADDR_BITS-1:5]
                                           + (NATIVE_ADDR_BITS+1)'(metadata_tile_q);
    wire [63:0] tile_scales;
    wire prep_done, prep_bad;
    wire [255:0] tile_bytes = {192'b0, tile_scales};
    assign guard_req_valid[META_PORT] = !reset && state_q == META_SEND;
    assign guard_req_op[META_PORT] = GUARD_WRITE;
    assign guard_req_beat[META_PORT] = tile_half_beat[NATIVE_ADDR_BITS:1];
    assign guard_req_tag[META_PORT] = metadata_tag_q;
    assign guard_req_data[META_PORT] = tile_half_beat[0] ? {tile_bytes, 256'b0} : {256'b0, tile_bytes};
    assign guard_req_strobe[META_PORT] = tile_half_beat[0] ? 64'hffffffff00000000 : 64'h00000000ffffffff;
    // Consume early/invalid echoes as diagnostics, never as an ACK.
    assign guard_rsp_ready[META_PORT] = !reset;
    wire meta_issued = guard_req_valid[META_PORT] && guard_req_ready[META_PORT];
    wire meta_return = guard_rsp_valid[META_PORT] && guard_rsp_ready[META_PORT];
    wire meta_ack = meta_return && (state_q == META_WAIT || meta_issued)
                  && guard_rsp_op[META_PORT] == GUARD_WRITE && guard_rsp_tag[META_PORT] == metadata_tag_q;
    wire unused_meta_corrected = guard_rsp_corrected[META_PORT];
    wire [511:0] unused_meta_reply_data = guard_rsp_data[META_PORT];

    if (ENABLE_MULTI_SHAPE) begin : g_scratch
        // Load and gather are disjoint. A single synchronous port avoids
        // a wide asynchronous mux or eight copies of the scale plane.
        reg [7:0] scales [MAX_BLOCKS];
        reg [7:0] read_byte_q;
        reg [10:0] column_base_q, read_addr_q;
        reg [7:0] tile_k_q;
        reg [3:0] issued_q;
        reg pipe_valid_q;
        reg [2:0] pipe_col_q;
        reg [63:0] tile_q;
        wire next_tile = meta_ack && !guard_rsp_error[META_PORT] && !meta_suspect_q && !final_tile;
        wire last_k = tile_k_q + 8'd1 == job_k_blocks;
        wire [10:0] next_column_base = last_k ? column_base_q + (11'(job_k_blocks) << 3) : column_base_q;
        wire [7:0] next_k = last_k ? 8'd0 : tile_k_q + 8'd1;
        wire read_pending = state_q == META_PREP && issued_q < 4'd8;
        wire read_issue = !reset && read_pending && read_addr_q < 11'(job_blocks);
        wire [9:0] scratch_addr = raw_fire ? 10'(raw_count_q) : read_addr_q[9:0];
        assign prep_bad = read_pending && read_addr_q >= 11'(job_blocks);
        assign prep_done = state_q == META_PREP && pipe_valid_q && pipe_col_q == 3'd7;
        assign tile_scales = tile_q;

        // No reset of payload storage; only the validated written extent
        // is addressable, and every tile overwrites all eight bytes.
        always_ff @(posedge clk) begin
            if (raw_fire)
                scales[scratch_addr] <= raw_byte;
            else if (read_issue)
                read_byte_q <= scales[scratch_addr];
        end

        always_ff @(posedge clk) begin
            if (reset || take_cmd) begin
                column_base_q <= '0;
                read_addr_q <= '0;
                tile_k_q <= '0;
                issued_q <= '0;
                pipe_valid_q <= 0;
                pipe_col_q <= '0;
                tile_q <= '0;
            end else if (last_raw || next_tile) begin
                column_base_q <= next_tile ? next_column_base : '0;
                tile_k_q <= next_tile ? next_k : '0;
                read_addr_q <= next_tile ? next_column_base + 11'(next_k) : '0;
                issued_q <= '0;
                pipe_valid_q <= 0;
            end else begin
                pipe_valid_q <= read_issue;
                if (read_issue) begin
                    issued_q <= issued_q + 1'b1;
                    pipe_col_q <= issued_q[2:0];
                    if (issued_q != 4'd7)
                        read_addr_q <= read_addr_q + 11'(job_k_blocks);
                end
                if (state_q == META_PREP && pipe_valid_q)
                    tile_q[8*pipe_col_q +: 8] <= read_byte_q;
            end
        end
    end else begin : g_fixed_scale_layout
        reg [255:0] raw_scales_q;
        wire [7:0] unused_fixed_k_blocks = job_k_blocks;
        assign prep_done = 0;
        assign prep_bad = 0;
        always_ff @(posedge clk) begin
            if (reset)
                raw_scales_q <= '0;
            else if (raw_fire)
                raw_scales_q[8*raw_count_q[4:0] +: 8] <= raw_byte;
        end
        for (genvar n = 0; n < 8; ++n) begin : g_columns
            localparam [2:0] COLUMN = 3'(n);
            wire [4:0] scale_index = {metadata_tile_q[1], COLUMN, metadata_tile_q[0]};
            assign tile_scales[8*n +: 8] = raw_scales_q[8*scale_index +: 8];
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            job_tag_q <= '0;
            b_base_q <= '0;
            raw_base_q <= '0;
            mx_b_base_q <= '0;
            error_q <= OK;
            corrected_q <= 0;
            raw_suspect_q <= 0;
            meta_suspect_q <= 0;
            raw_count_q <= '0;
            metadata_tile_q <= '0;
            metadata_tag_q <= '0;
        end else begin
            case (state_q)
                IDLE: if (take_cmd) begin
                    job_tag_q <= cmd_tag;
                    b_base_q <= cmd_b_base;
                    raw_base_q <= cmd_raw_scale_base;
                    mx_b_base_q <= cmd_mx_b_base;
                    error_q <= preflight;
                    corrected_q <= 0;
                    raw_suspect_q <= 0;
                    meta_suspect_q <= 0;
                    raw_count_q <= '0;
                    metadata_tile_q <= '0;
                    state_q <= launch_stage ? STAGING : RESPONSE;
                end
                STAGING: if (stage_rsp_valid && stage_rsp_ready) begin
                    if (stage_error != OK || !stage_counts_ok) begin
                        error_q <= stage_error != OK ? stage_error : BAD_STAGE_RECEIPT;
                        state_q <= RESPONSE;
                    end else begin
                        corrected_q <= stage_corrected;
                        state_q <= RAW_START;
                    end
                end
                RAW_START: state_q <= RAW_COLLECT;
                RAW_COLLECT: begin
                    if (raw_wrong) raw_suspect_q <= 1;
                    if (raw_response && raw_response_ready && raw_response_corrected)
                        corrected_q <= 1;
                    if (raw_error || !raw_active) begin
                        error_q <= RAW_READ_ERROR;
                        state_q <= RESPONSE;
                    end else if (raw_fire) begin
                        raw_count_q <= raw_count_q + 1'b1;
                        if (last_raw) begin
                            metadata_tag_q <= metadata_tag_q + 1'b1;
                            state_q <= ENABLE_MULTI_SHAPE ? META_PREP : META_SEND;
                        end
                    end
                end
                META_PREP: begin
                    // No put is live between tiles. An unexpected echo
                    // cannot serve as a completion of the next tile.
                    if (meta_return) begin
                        error_q <= META_WRITE_ERROR;
                        state_q <= RESPONSE;
                    end else if (prep_bad) begin
                        error_q <= RAW_READ_ERROR;
                        state_q <= RESPONSE;
                    end else if (prep_done) begin
                        state_q <= META_SEND;
                    end
                end
                META_SEND, META_WAIT: begin
                    if (meta_return && !meta_ack)
                        meta_suspect_q <= 1;
                    if (meta_ack) begin
                        if (guard_rsp_error[META_PORT] || meta_suspect_q) begin
                            error_q <= META_WRITE_ERROR;
                            state_q <= RESPONSE;
                        end else if (final_tile) begin
                            state_q <= RESPONSE;
                        end else begin
                            metadata_tile_q <= metadata_tile_q + 1'b1;
                            metadata_tag_q <= metadata_tag_q + 1'b1;
                            state_q <= ENABLE_MULTI_SHAPE ? META_PREP : META_SEND;
                        end
                    end else if (meta_issued) begin
                        state_q <= META_WAIT;
                    end
                end
                RESPONSE: if (rsp_ready) state_q <= IDLE;
                default: state_q <= IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    initial assert (NATIVE_ADDR_BITS >= 1 && ADDR_BITS <= 64 && CLIENT_TAG_BITS >= 2 && TAGS_OK && JOB_TAG_BITS >= 1);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid && $stable({rsp_tag, rsp_error, rsp_publish, rsp_layout_version,
            rsp_b_base, rsp_b_bytes, rsp_mx_b_base, rsp_mx_b_bytes, rsp_read_corrected}));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid[META_PORT] && !guard_req_ready[META_PORT] |=> guard_req_valid[META_PORT]
        && $stable({guard_req_op[META_PORT], guard_req_beat[META_PORT], guard_req_tag[META_PORT],
                    guard_req_data[META_PORT], guard_req_strobe[META_PORT]}));
    assert property (@(posedge clk) disable iff (reset)
        meta_issued |-> raw_count_q == job_blocks && !raw_active);
    assert property (@(posedge clk) disable iff (reset)
        rsp_publish |-> raw_count_q == job_blocks && final_tile && !raw_active && !(|guard_req_valid));
    assert property (@(posedge clk) disable iff (reset)
        rsp_publish && !$past(rsp_publish) |-> $past(meta_ack && final_tile
                                                      && !meta_suspect_q && !guard_rsp_error[META_PORT]));
`endif
endmodule

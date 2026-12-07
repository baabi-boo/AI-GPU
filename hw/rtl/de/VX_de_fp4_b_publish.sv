// SPDX-License-Identifier: Apache-2.0
//
// Opt-in publication boundary for one private AF4S B job in the bounded
// N16 / logical K64 profile. Reuses native staging; raw scales remain
// private and are never the B metadata address offered to a consumer.
module VX_de_fp4_b_publish #(
    parameter integer NATIVE_ADDR_BITS = 25,
    parameter integer CLIENT_TAG_BITS = 8,
    parameter integer JOB_TAG_BITS = 8,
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
    localparam [31:0] B_BYTES = 512, RAW_BYTES = 32, MX_B_BYTES = 128;
    localparam integer WIDE = (ADDR_BITS > 32 ? ADDR_BITS : 32) + 1;
    localparam [WIDE-1:0] APERTURE_END = WIDE'(1) << ADDR_BITS;

    function automatic logic overlaps(input logic [WIDE-1:0] lo0, end0, lo1, end1);
        overlaps = lo0 < end1 && lo1 < end0;
    endfunction
    wire [WIDE-1:0] source_lo = WIDE'(cmd_source_base), b_lo = WIDE'(cmd_b_base);
    wire [WIDE-1:0] raw_lo = WIDE'(cmd_raw_scale_base), mx_lo = WIDE'(cmd_mx_b_base);
    wire [WIDE-1:0] source_end = source_lo + WIDE'(cmd_input_bytes), b_end = b_lo + WIDE'(B_BYTES);
    wire [WIDE-1:0] raw_end = raw_lo + WIDE'(RAW_BYTES), mx_end = mx_lo + WIDE'(MX_B_BYTES);
    wire profile_ok = cmd_n_columns == 16'd16 && cmd_logical_k == 16'd64;
    wire frame_span_ok = cmd_input_bytes >= 32'd72 && cmd_input_bytes <= 32'd584;
    wire spans_ok = cmd_b_base[3:0] == 0 && cmd_mx_b_base[4:0] == 0
                 && cmd_b_capacity >= B_BYTES && cmd_raw_scale_capacity >= RAW_BYTES && cmd_mx_b_capacity >= MX_B_BYTES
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

    typedef enum logic [2:0] {IDLE, STAGING, RAW_START, RAW_COLLECT, META_SEND, META_WAIT, RESPONSE} state_t;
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
    wire stage_counts_ok = stage_blocks == 16'd32 && stage_b_bytes == B_BYTES && stage_raw_bytes == RAW_BYTES;

    wire raw_active, raw_error, raw_valid;
    wire [7:0] raw_byte;
    wire [31:0] unused_raw_bytes_left;
    wire raw_request, raw_request_ready, raw_response, raw_response_ready, raw_response_corrected, raw_response_error;
    wire [ADDR_BITS-1:0] raw_request_address;
    wire [1:0] raw_request_size;
    wire [63:0] raw_response_data;

    assign cmd_ready = !reset && state_q == IDLE && stage_cmd_ready && !raw_active;
    wire take_cmd = cmd_valid && cmd_ready;
    wire launch_stage = take_cmd && preflight == OK;
    assign rsp_valid = !reset && state_q == RESPONSE;
    assign rsp_error = rsp_valid ? error_q : OK;
    assign rsp_tag = rsp_valid ? job_tag_q : '0;
    assign rsp_publish = rsp_valid && error_q == OK;
    assign rsp_layout_version = rsp_publish ? 8'd1 : '0;
    assign rsp_b_base = rsp_publish ? b_base_q : '0;
    assign rsp_b_bytes = rsp_publish ? B_BYTES : '0;
    assign rsp_mx_b_base = rsp_publish ? mx_b_base_q : '0;
    assign rsp_mx_b_bytes = rsp_publish ? MX_B_BYTES : '0;
    assign rsp_read_corrected = rsp_publish && corrected_q;

    VX_de_fp4_native_stage #(
        .NATIVE_ADDR_BITS(NATIVE_ADDR_BITS), .NATIVE_DATA_BITS(512), .CLIENT_TAG_BITS(CLIENT_TAG_BITS), .MAX_BLOCKS(32)
    ) u_stage (
        .clk, .reset, .cmd_valid(launch_stage), .cmd_ready(stage_cmd_ready),
        .cmd_source_base, .cmd_input_bytes, .cmd_blocks(16'd32),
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

    reg [5:0] raw_count_q;
    reg [255:0] raw_scales_q;
    wire raw_ready = state_q == RAW_COLLECT && raw_count_q < 6'd32;
    VX_dxa_v2_de_feed #(.ADDR_WIDTH(ADDR_BITS)) u_scale_feed (
        .clk, .reset, .start(!reset && state_q == RAW_START), .stop(1'b0),
        .base_addr(raw_base_q), .input_bytes(RAW_BYTES),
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

    reg [1:0] metadata_tile_q;
    reg [CLIENT_TAG_BITS-1:0] metadata_tag_q;
    // Runtime range and alignment were checked before any access.
    wire [NATIVE_ADDR_BITS:0] tile_half_beat = mx_b_base_q[ADDR_BITS-1:5]
                                           + (NATIVE_ADDR_BITS+1)'(metadata_tile_q);
    wire [63:0] tile_scales;
    for (genvar n = 0; n < 8; ++n) begin : g_columns
        // tile[1] selects columns 0..7 or 8..15; tile[0] is kb=0/1.
        // The incoming raw plane is column-major s[n*2+kb].
        localparam [2:0] COLUMN = 3'(n);
        wire [4:0] scale_index = {metadata_tile_q[1], COLUMN, metadata_tile_q[0]};
        assign tile_scales[8*n +: 8] = raw_scales_q[8*scale_index +: 8];
    end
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
            raw_scales_q <= '0;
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
                    end else if (raw_valid && raw_ready) begin
                        raw_scales_q[8*raw_count_q[4:0] +: 8] <= raw_byte;
                        raw_count_q <= raw_count_q + 1'b1;
                        if (raw_count_q == 6'd31) begin
                            metadata_tag_q <= metadata_tag_q + 1'b1;
                            state_q <= META_SEND;
                        end
                    end
                end
                META_SEND, META_WAIT: begin
                    if (meta_return && !meta_ack)
                        meta_suspect_q <= 1;
                    if (meta_ack) begin
                        if (guard_rsp_error[META_PORT] || meta_suspect_q) begin
                            error_q <= META_WRITE_ERROR;
                            state_q <= RESPONSE;
                        end else if (metadata_tile_q == 2'd3) begin
                            state_q <= RESPONSE;
                        end else begin
                            metadata_tile_q <= metadata_tile_q + 1'b1;
                            metadata_tag_q <= metadata_tag_q + 1'b1;
                            state_q <= META_SEND;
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
    initial assert (NATIVE_ADDR_BITS >= 1 && ADDR_BITS <= 64 && CLIENT_TAG_BITS >= 2 && JOB_TAG_BITS >= 1);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid && $stable({rsp_tag, rsp_error, rsp_publish, rsp_layout_version,
            rsp_b_base, rsp_b_bytes, rsp_mx_b_base, rsp_mx_b_bytes, rsp_read_corrected}));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid[META_PORT] && !guard_req_ready[META_PORT] |=> guard_req_valid[META_PORT]
        && $stable({guard_req_op[META_PORT], guard_req_beat[META_PORT], guard_req_tag[META_PORT],
                    guard_req_data[META_PORT], guard_req_strobe[META_PORT]}));
    assert property (@(posedge clk) disable iff (reset)
        rsp_publish |-> raw_count_q == 6'd32 && metadata_tile_q == 2'd3 && !raw_active && !(|guard_req_valid));
    assert property (@(posedge clk) disable iff (reset)
        rsp_publish && !$past(rsp_publish) |-> $past(meta_ack && metadata_tile_q == 2'd3
                                                      && !meta_suspect_q && !guard_rsp_error[META_PORT]));
`endif
endmodule

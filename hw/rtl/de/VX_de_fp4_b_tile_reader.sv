// SPDX-License-Identifier: Apache-2.0
//
// One acquired AF4S B publication, one tile outstanding. Bind launch_fire
// to the *actual* capacity-gated publisher command handshake and pub_* to
// that publisher's terminal channel. The owner must retain immutable B/MX
// storage until idle release. This is not a cache, allocator or stock bind.
module VX_de_fp4_b_tile_reader #(
    parameter int NATIVE_ADDR_BITS = 25,
    parameter int CLIENT_TAG_BITS = 8,
    parameter int JOB_TAG_BITS = 8,
    parameter int TILE_TAG_BITS = 8,
    localparam int ADDR_BITS = NATIVE_ADDR_BITS + 6
) (
    input wire clk,
    input wire reset,

    output wire launch_ready,
    input wire launch_fire,
    input wire [JOB_TAG_BITS-1:0] launch_tag,
    input wire [15:0] launch_n_columns,
    input wire [15:0] launch_logical_k,

    input wire pub_valid,
    output wire pub_ready,
    input wire [JOB_TAG_BITS-1:0] pub_tag,
    input wire pub_publish,
    input wire [3:0] pub_error,
    input wire [7:0] pub_layout_version,
    input wire [ADDR_BITS-1:0] pub_b_base,
    input wire [31:0] pub_b_bytes,
    input wire [ADDR_BITS-1:0] pub_mx_b_base,
    input wire [31:0] pub_mx_b_bytes,

    output wire lease_valid,
    output logic [2:0] lease_status,
    input wire release_valid,
    output wire release_ready,

    input wire tile_valid,
    output wire tile_ready,
    input wire [TILE_TAG_BITS-1:0] tile_tag,
    input wire [15:0] tile_n,
    input wire [15:0] tile_k_block,

    output wire rsp_valid,
    input wire rsp_ready,
    output wire [JOB_TAG_BITS-1:0] rsp_job_tag,
    output logic [TILE_TAG_BITS-1:0] rsp_tile_tag,
    output logic [15:0] rsp_tile_n,
    output logic [15:0] rsp_k_block,
    output logic [2:0] rsp_status,
    output wire [7:0][127:0] rsp_b_tile,
    output wire [7:0][7:0] rsp_scale_b,
    output wire rsp_corrected,

    // Dedicated guard read client. Op=0, data=0 and strobe=0 for every
    // request. Tags identify ordinals only within this tile, not epochs.
    output wire guard_req_valid,
    input wire guard_req_ready,
    output wire [1:0] guard_req_op,
    output wire [NATIVE_ADDR_BITS-1:0] guard_req_beat,
    output wire [CLIENT_TAG_BITS-1:0] guard_req_tag,
    output wire [511:0] guard_req_data,
    output wire [63:0] guard_req_strobe,
    input wire guard_rsp_valid,
    output wire guard_rsp_ready,
    input wire [1:0] guard_rsp_op,
    input wire [CLIENT_TAG_BITS-1:0] guard_rsp_tag,
    input wire [511:0] guard_rsp_data,
    input wire guard_rsp_corrected,
    input wire guard_rsp_error,

    output logic protocol_fault
);
    localparam logic [2:0] OK = 3'd0, BAD_PUBLICATION = 3'd1, BAD_GEOMETRY = 3'd2,
                           BAD_SPANS = 3'd3, READ_ERROR = 3'd4, BAD_PADDING = 3'd5,
                           PROTOCOL_ERROR = 3'd6;
    localparam logic [1:0] READ_OP = 2'b00;
    localparam int WIDE = (ADDR_BITS > 32 ? ADDR_BITS : 32) + 1;
    localparam int UNIT_BITS = ADDR_BITS - 4;  // physical 16-byte units
    localparam logic [WIDE-1:0] APERTURE_END = WIDE'(1) << ADDR_BITS;
    typedef enum logic [2:0] {IDLE, WAIT_PUB, LEASE_IDLE, READ_SEND, READ_WAIT, HELD} state_t;
    state_t state_r;

    logic [JOB_TAG_BITS-1:0] job_tag_r;
    logic launch_shape_r;
    logic [10:0] blocks_r;
    logic [7:0] n_tiles_r, k_blocks_r;
    logic [UNIT_BITS-1:0] b_base_r, mx_base_r;
    logic [9:0] block_r;
    logic [6:0] mx_tile_r;
    logic [3:0] part_r;
    logic poisoned_r, corrected_r;
    logic [7:0][127:0] b_stage_r;
    logic [7:0][7:0] scale_stage_r;

`ifndef SYNTHESIS
    initial begin
        if (NATIVE_ADDR_BITS < 1 || CLIENT_TAG_BITS < 4 || JOB_TAG_BITS < 1 || TILE_TAG_BITS < 1)
            $fatal(1, "VX_de_fp4_b_tile_reader: unsupported address or tag geometry");
    end
`endif

    // Shape is not carried by the publication result. Two different shapes
    // can have the same byte lengths; save only the actual launch's checked
    // geometry and never take a shape from the tile consumer.
    wire [10:0] launch_kb = launch_logical_k[15:5];
    wire [26:0] launch_blocks = 27'(launch_n_columns) * 27'(launch_kb);
    wire launch_shape = launch_n_columns != '0 && launch_n_columns[2:0] == '0 &&
                        launch_kb != '0 && launch_logical_k[4:0] == '0 &&
                        launch_blocks >= 27'd8 && launch_blocks <= 27'd1024;

    wire [31:0] expected_b_bytes = 32'(blocks_r) << 4;
    wire [31:0] expected_mx_bytes = 32'(blocks_r) << 2;
    wire [WIDE-1:0] b_lo = WIDE'(pub_b_base), mx_lo = WIDE'(pub_mx_b_base);
    wire [WIDE-1:0] b_end = b_lo + WIDE'(expected_b_bytes);
    wire [WIDE-1:0] mx_end = mx_lo + WIDE'(expected_mx_bytes);
    wire spans_ok = pub_b_base[3:0] == '0 && pub_mx_b_base[4:0] == '0 &&
                    pub_b_bytes == expected_b_bytes && pub_mx_b_bytes == expected_mx_bytes &&
                    b_end <= APERTURE_END && mx_end <= APERTURE_END &&
                    ((b_end <= mx_lo) || (mx_end <= b_lo));
    wire [2:0] acquisition_status = (!pub_publish || pub_error != '0 || pub_layout_version != 8'd1)
                                  ? BAD_PUBLICATION : (!launch_shape_r ? BAD_GEOMETRY :
                                    (!spans_ok ? BAD_SPANS : OK));

    // Compute both addresses from a shared tile*KB product. Column stride
    // is KB 16-byte units; the 32-byte MX record has a tile-major index.
    // Check the full last-column and record indices before narrowing.
    wire [23:0] tile_k_base = 24'(tile_n) * 24'(k_blocks_r);
    wire [24:0] mx_index = 25'(tile_k_base) + 25'(tile_k_block);
    wire [27:0] first_block = (28'(tile_k_base) << 3) + 28'(tile_k_block);
    wire [27:0] last_block = first_block + ((28'(k_blocks_r) << 3) - 28'(k_blocks_r));
    wire coords_ok = tile_n < 16'(n_tiles_r) && tile_k_block < 16'(k_blocks_r) &&
                     last_block < 28'(blocks_r) && mx_index < (25'(blocks_r) >> 3);
    wire meta_part = part_r == 4'd8;
    wire [UNIT_BITS-1:0] active_addr = meta_part ? mx_base_r + (UNIT_BITS'(mx_tile_r) << 1)
                                                 : b_base_r + UNIT_BITS'(block_r);
    // Every checked 16B B slice and aligned 32B MX record lies in one beat.
    wire [127:0] b_piece = guard_rsp_data[{active_addr[1:0], 7'b0} +: 128];
    wire [255:0] mx_piece = active_addr[1] ? guard_rsp_data[511:256] : guard_rsp_data[255:0];

    assign launch_ready = !reset && state_r == IDLE;
    assign pub_ready = !reset;
    assign lease_valid = !reset && (state_r == LEASE_IDLE || state_r == READ_SEND ||
                                   state_r == READ_WAIT || state_r == HELD);
    assign release_ready = !reset && state_r == LEASE_IDLE;
    assign tile_ready = release_ready && !release_valid;
    assign rsp_valid = !reset && state_r == HELD;
    assign rsp_job_tag = job_tag_r;
    wire usable = rsp_valid && rsp_status == OK;
    assign rsp_b_tile = usable ? b_stage_r : '0;
    assign rsp_scale_b = usable ? scale_stage_r : '0;
    assign rsp_corrected = usable && corrected_r;

    assign guard_req_valid = !reset && state_r == READ_SEND;
    assign guard_req_op = READ_OP;
    assign guard_req_beat = active_addr[UNIT_BITS-1:2];
    assign guard_req_tag = CLIENT_TAG_BITS'(part_r);
    assign guard_req_data = '0;
    assign guard_req_strobe = '0;
    // Drain old/unexpected echoes rather than leaving them parked until an
    // acceptance. There is no assertion of same-tag replay discrimination.
    assign guard_rsp_ready = !reset;
    wire publication_fire = pub_valid && pub_ready;
    wire owned_publication = state_r == WAIT_PUB && pub_tag == job_tag_r;
    wire echo = guard_rsp_valid && guard_rsp_ready;
    wire matched_read = state_r == READ_WAIT && guard_rsp_tag == guard_req_tag &&
                        guard_rsp_op == READ_OP;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_r <= IDLE;
            job_tag_r <= '0;
            launch_shape_r <= 1'b0;
            blocks_r <= '0;
            n_tiles_r <= '0;
            k_blocks_r <= '0;
            b_base_r <= '0;
            mx_base_r <= '0;
            lease_status <= '0;
            block_r <= '0;
            mx_tile_r <= '0;
            part_r <= '0;
            poisoned_r <= 1'b0;
            corrected_r <= 1'b0;
            b_stage_r <= '0;
            scale_stage_r <= '0;
            rsp_tile_tag <= '0;
            rsp_tile_n <= '0;
            rsp_k_block <= '0;
            rsp_status <= '0;
            protocol_fault <= 1'b0;
        end else begin
            if ((launch_fire && !launch_ready) || (publication_fire && !owned_publication) ||
                (echo && !matched_read))
                protocol_fault <= 1'b1;
            case (state_r)
                IDLE: if (launch_fire) begin
                    job_tag_r <= launch_tag;
                    launch_shape_r <= launch_shape;
                    blocks_r <= launch_shape ? 11'(launch_blocks) : '0;
                    n_tiles_r <= launch_shape ? 8'(launch_n_columns[15:3]) : '0;
                    k_blocks_r <= launch_shape ? 8'(launch_kb) : '0;
                    state_r <= WAIT_PUB;
                end
                WAIT_PUB: if (publication_fire && owned_publication) begin
                    lease_status <= acquisition_status;
                    b_base_r <= acquisition_status == OK ? pub_b_base[ADDR_BITS-1:4] : '0;
                    mx_base_r <= acquisition_status == OK ? pub_mx_b_base[ADDR_BITS-1:4] : '0;
                    state_r <= LEASE_IDLE;
                end
                LEASE_IDLE: begin
                    if (release_valid) begin
                        b_base_r <= '0;
                        mx_base_r <= '0;
                        state_r <= IDLE;
                    end else if (tile_valid) begin
                        rsp_tile_tag <= tile_tag;
                        rsp_tile_n <= tile_n;
                        rsp_k_block <= tile_k_block;
                        poisoned_r <= 1'b0;
                        corrected_r <= 1'b0;
                        b_stage_r <= '0;
                        scale_stage_r <= '0;
                        if (lease_status != OK || !coords_ok) begin
                            rsp_status <= lease_status != OK ? lease_status : BAD_GEOMETRY;
                            state_r <= HELD;
                        end else begin
                            rsp_status <= OK;
                            block_r <= 10'(first_block);
                            mx_tile_r <= 7'(mx_index);
                            part_r <= '0;
                            state_r <= READ_SEND;
                        end
                    end
                end
                READ_SEND: begin
                    // A registered guard cannot return this unaccepted
                    // request. Poison without retracting the held offer.
                    if (echo)
                        poisoned_r <= 1'b1;
                    if (guard_req_ready)
                        state_r <= READ_WAIT;
                end
                READ_WAIT: if (echo) begin
                    if (!matched_read) begin
                        // The real terminal is still owed. Never retire
                        // this tile or reuse the client before it arrives.
                        poisoned_r <= 1'b1;
                    end else if (poisoned_r || guard_rsp_error) begin
                        rsp_status <= poisoned_r ? PROTOCOL_ERROR : READ_ERROR;
                        state_r <= HELD;
                    end else if (meta_part) begin
                        if (mx_piece[255:64] != '0)
                            rsp_status <= BAD_PADDING;
                        else begin
                            scale_stage_r <= mx_piece[63:0];
                            corrected_r <= corrected_r || guard_rsp_corrected;
                        end
                        state_r <= HELD;
                    end else begin
                        b_stage_r[part_r[2:0]] <= b_piece;
                        corrected_r <= corrected_r || guard_rsp_corrected;
                        if (part_r != 4'd7)
                            block_r <= block_r + 10'(k_blocks_r);
                        part_r <= part_r + 4'd1;
                        state_r <= READ_SEND;
                    end
                end
                HELD: if (rsp_ready)
                    state_r <= LEASE_IDLE;
                default: state_r <= IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !guard_req_ready |=> guard_req_valid &&
            $stable({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid &&
            $stable({rsp_job_tag, rsp_tile_tag, rsp_tile_n, rsp_k_block,
                     rsp_status, rsp_b_tile, rsp_scale_b, rsp_corrected}));
    assert property (@(posedge clk) disable iff (reset)
        !usable |-> rsp_b_tile == '0 && rsp_scale_b == '0 && !rsp_corrected);
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid |-> lease_valid && lease_status == OK && part_r <= 4'd8);
    assert property (@(posedge clk) disable iff (reset)
        protocol_fault |=> protocol_fault);
`endif
endmodule

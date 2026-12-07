// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// One opt-in verified gzip import. The actual P49 store must report a
// clean acknowledged 64-byte record before the real P9 CTA service
// can be offered the fixed rank-1 16 x 4-byte transfer from HBM.
//
// One trusted submission retains its source grant, intermediate HBM
// allocation, LMEM grants and CTA endpoint assignments through the
// actual selected aggregate and the accepted host result. lease_valid
// is local occupancy, not an allocator or global memory authority.
// Partial child counts describe completed writes, not rollback. Reset
// is coordinated with the guard, DMA endpoints and their consumers.
// This fixed path implies neither stock dispatch nor isolation from other ports.
module VX_dxa_v2_gzip_readahead_cta_import #(
    parameter integer ADDR_WIDTH = 48,
    parameter integer LMEM_ADDR_WIDTH = 18,
    parameter integer NUM_CTA = 8,
    parameter integer JOB_TAG_BITS = 8,
    parameter integer GUARD_TAG_BITS = 8,
    parameter integer LMEM_ENDPOINT_ROWS = 128,
    parameter integer DE_HISTORY_BYTES = 65536,
    parameter logic [GUARD_TAG_BITS-1:0] SOURCE_READ_TAG = GUARD_TAG_BITS'(8'hd0),
    parameter logic [GUARD_TAG_BITS-1:0] CTA_READ_TAG = GUARD_TAG_BITS'(8'hd1),
    localparam integer COUNT_WIDTH = LMEM_ADDR_WIDTH + 1
) (
    input wire                                     clk,
    input wire                                     reset,

    input  wire                                    cmd_valid,
    output wire                                    cmd_ready,
    input  wire   [JOB_TAG_BITS-1:0]               cmd_tag,
    input  wire   [ADDR_WIDTH-1:0]                 cmd_base,
    input  wire   [31:0]                           cmd_bytes,
    input  wire   [31:0]                           cmd_window_base,
    input  wire   [31:0]                           cmd_window_end,
    input  wire   [ADDR_WIDTH-1:0]                 cmd_dst_addr,
    input  wire   [31:0]                           cmd_dst_window_base,
    input  wire   [31:0]                           cmd_dst_window_end,
    input wire    [LMEM_ADDR_WIDTH-1:0]            cmd_lmem_base,
    input wire    [COUNT_WIDTH-1:0]                cmd_lmem_window_base,
    input wire    [COUNT_WIDTH-1:0]                cmd_lmem_window_end,
    input wire    [NUM_CTA-1:0]                    cmd_cta_mask,
    input wire                                     aggregate_terminal_allow,

    // One shared guard: two source read clients, one store client, and
    // one actual P9 payload read client. No HBM payload bypass.
    output wire   [3:0]                            guard_req_valid,
    input  wire   [3:0]                            guard_req_ready,
    output wire   [3:0][1:0]                       guard_req_op,
    output wire   [3:0][24:0]                      guard_req_beat,
    output wire   [3:0][GUARD_TAG_BITS-1:0]        guard_req_tag,
    output wire   [3:0][511:0]                     guard_req_data,
    output wire   [3:0][63:0]                      guard_req_strobe,
    input  wire   [3:0]                            guard_rsp_valid,
    output wire   [3:0]                            guard_rsp_ready,
    input  wire   [3:0][1:0]                       guard_rsp_op,
    input  wire   [3:0][GUARD_TAG_BITS-1:0]        guard_rsp_tag,
    input  wire   [3:0][511:0]                     guard_rsp_data,
    input  wire   [3:0]                            guard_rsp_corrected,
    input  wire   [3:0]                            guard_rsp_error,

    VX_mem_bus_if.master dma_bus_if [NUM_CTA],
    output wire   [NUM_CTA-1:0]                    cta_valid,
    input  wire   [NUM_CTA-1:0]                    cta_ready,
    output wire   [NUM_CTA-1:0][JOB_TAG_BITS-1:0]  cta_tag,
    output wire   [NUM_CTA-1:0][1:0]               cta_outcome,
    output wire   [NUM_CTA-1:0][COUNT_WIDTH-1:0]   cta_bytes,

    output wire                                    rsp_valid,
    input wire                                     rsp_ready,
    output logic  [JOB_TAG_BITS-1:0]               rsp_tag,
    output logic  [2:0]                            rsp_status,
    output logic                                   rsp_store_valid,
    output logic  [2:0]                            rsp_store_status,
    output logic                                   rsp_verify_valid,
    output logic  [1:0]                            rsp_verify_status,
    output logic                                   rsp_source_valid,
    output logic  [1:0]                            rsp_source_status,
    output logic  [31:0]                           rsp_source_bytes,
    output logic                                   rsp_source_prefix_corrected,
    output logic                                   rsp_gzip_valid,
    output logic  [2:0]                            rsp_gzip_status,
    output logic  [2:0]                            rsp_raw_error,
    output logic  [6:0]                            rsp_staged_bytes,
    output logic  [6:0]                            rsp_committed_bytes,
    output logic                                   rsp_agg_valid,
    output logic  [NUM_CTA-1:0]                    rsp_agg_cta_mask,
    output logic  [NUM_CTA-1:0]                    rsp_agg_notified_mask,
    output logic  [1:0]                            rsp_agg_outcome,
    output logic  [3:0]                            rsp_agg_status,
    output logic  [2:0]                            rsp_agg_codec_status,
    output logic  [NUM_CTA-1:0][COUNT_WIDTH-1:0]   rsp_agg_bytes,

    output wire                                    lease_valid,
    output wire   [JOB_TAG_BITS-1:0]               lease_tag,
    output logic  [ADDR_WIDTH-1:0]                 lease_intermediate_addr,
    output logic  [NUM_CTA-1:0]                    lease_cta_mask,
    output wire   [1:0]                            source_guard_protocol_fault,
    output wire                                    source_protocol_fault,
    output wire                                    verify_protocol_fault,
    output wire                                    store_protocol_fault,
    output wire                                    cta_guard_protocol_fault,
    output wire                                    cta_receiver_protocol_fault,
    output wire                                    cta_dispatch_protocol_fault,
    output wire                                    cta_hbm_corrected_pulse,
    output logic                                   import_protocol_fault
);

    wire store_cmd_ready, cta_cmd_ready;
    wire store_rsp_valid;
    wire store_rsp_ready;
    wire [JOB_TAG_BITS-1:0] store_rsp_tag;
    wire [2:0] store_rsp_status;
    wire store_rsp_verify_valid;
    wire [1:0] store_rsp_verify_status;
    wire store_rsp_source_valid;
    wire [1:0] store_rsp_source_status;
    wire [31:0] store_rsp_source_bytes;
    wire store_rsp_source_prefix_corrected;
    wire store_rsp_gzip_valid;
    wire [2:0] store_rsp_gzip_status;
    wire [2:0] store_rsp_raw_error;
    wire [6:0] store_rsp_staged_bytes;
    wire [6:0] store_rsp_committed_bytes;

    wire agg_valid;
    wire agg_ready;
    wire [JOB_TAG_BITS-1:0] agg_tag;
    wire [NUM_CTA-1:0] agg_cta_mask;
    wire [NUM_CTA-1:0] agg_notified_mask;
    wire [1:0] agg_outcome;
    wire [3:0] agg_status;
    wire [2:0] agg_codec_status;
    wire [NUM_CTA-1:0][COUNT_WIDTH-1:0] agg_bytes;

    localparam integer DIM_WIDTH = 8;
    localparam integer TARGET_BITS = COUNT_WIDTH + 1;
    localparam [TARGET_BITS-1:0] LMEM_LIMIT = TARGET_BITS'(LMEM_ENDPOINT_ROWS) << 5;
    localparam [6:0] RECORD_BYTES = 7'd64;
    localparam [4:0][DIM_WIDTH-1:0] FIXED_SHAPE = (5*DIM_WIDTH)'(16);
    localparam [4:0][ADDR_WIDTH-1:0] FIXED_STRIDES = (5*ADDR_WIDTH)'(4);
    localparam [2:0] OK = 3'd0, BAD_TARGET = 3'd1, STORE_FAIL = 3'd2,
                     CTA_FAIL = 3'd3, PROTOCOL_FAIL = 3'd4;
    localparam [2:0] STORE_OK = 3'd0, GZIP_OK = 3'd0;
    localparam [1:0] VERIFY_OK = 2'd0, SOURCE_OK = 2'd0, CTA_OK = 2'd0;

    typedef enum logic [2:0] {
        S_IDLE, S_STORE_OFFER, S_STORE_WAIT, S_CTA_OFFER,
        S_CTA_WAIT, S_HELD, S_QUARANTINE
    } state_t;
    state_t state_q;

    logic [ADDR_WIDTH-1:0] base_q;
    logic [31:0] input_bytes_q, window_base_q, window_end_q, dst_window_base_q, dst_window_end_q;
    logic [LMEM_ADDR_WIDTH-1:0] lmem_base_q;
    logic suspect_q;

    // Every 4-byte element stays within a row, even at a non-row-aligned
    // base. Validate the entire 64-byte destination before any store.
    // The stock endpoints preserve bytes beyond the emitted strobes.
    wire [TARGET_BITS-1:0] target_begin = TARGET_BITS'(cmd_lmem_base);
    wire [TARGET_BITS-1:0] target_end = target_begin + TARGET_BITS'(RECORD_BYTES);
    wire target_ok = (|cmd_cta_mask) && cmd_lmem_base[1:0] == 0
                  && cmd_lmem_window_base[1:0] == 0 && cmd_lmem_window_end[1:0] == 0
                  && cmd_lmem_window_base < cmd_lmem_window_end
                  && TARGET_BITS'(cmd_lmem_window_end) <= LMEM_LIMIT
                  && target_begin >= TARGET_BITS'(cmd_lmem_window_base)
                  && target_end <= TARGET_BITS'(cmd_lmem_window_end);

    assign cmd_ready = !reset && state_q == S_IDLE;
    wire cmd_fire = cmd_valid && cmd_ready;
    assign lease_valid = !reset && state_q != S_IDLE;
    assign lease_tag = rsp_tag;
    assign rsp_valid = !reset && state_q == S_HELD;
    wire rsp_fire = rsp_valid && rsp_ready;

    wire store_cmd_valid = !reset && state_q == S_STORE_OFFER;
    wire store_cmd_fire = store_cmd_valid && store_cmd_ready;
    wire store_rsp_owned = state_q == S_STORE_WAIT && store_rsp_tag == rsp_tag;
    assign store_rsp_ready = !reset && store_rsp_owned;
    wire store_rsp_fire = store_rsp_valid && store_rsp_ready;
    wire store_success_shape = store_rsp_committed_bytes == RECORD_BYTES
                             && store_rsp_verify_valid && store_rsp_verify_status == VERIFY_OK
                             && store_rsp_source_valid && store_rsp_source_status == SOURCE_OK
                             && store_rsp_source_bytes == input_bytes_q
                             && store_rsp_gzip_valid && store_rsp_gzip_status == GZIP_OK
                             && store_rsp_raw_error == 0 && store_rsp_staged_bytes == RECORD_BYTES;
    wire bad_store_terminal = store_rsp_fire && ((store_rsp_status == STORE_OK)
                            ? !store_success_shape : store_rsp_committed_bytes != 0);

    // No payload starts from a WRITE offer or a native admission: only
    // the accepted P49 receipt can enter the later P9 offering phase.
    wire cta_cmd_valid = !reset && state_q == S_CTA_OFFER;
    wire cta_cmd_fire = cta_cmd_valid && cta_cmd_ready;
    wire agg_owned = state_q == S_CTA_WAIT && agg_tag == rsp_tag && agg_cta_mask == lease_cta_mask;
    assign agg_ready = !reset && agg_owned && aggregate_terminal_allow;
    wire agg_fire = agg_valid && agg_ready;
    wire [NUM_CTA-1:0] full_cta_bytes;
    for (genvar lane = 0; lane < NUM_CTA; ++lane) begin : g_agg_check
        assign full_cta_bytes[lane] = agg_bytes[lane]
            == (lease_cta_mask[lane] ? COUNT_WIDTH'(RECORD_BYTES) : COUNT_WIDTH'(0));
    end
    wire agg_success_shape = agg_status == 0 && agg_codec_status == 0
                          && agg_notified_mask == lease_cta_mask && (&full_cta_bytes);
    wire bad_agg_terminal = agg_fire && agg_outcome == CTA_OK && !agg_success_shape;
    wire local_fault_now = (store_rsp_valid && !store_rsp_owned) || (agg_valid && !agg_owned)
                        || bad_store_terminal || bad_agg_terminal;
    wire store_committed_clean = store_rsp_fire && store_rsp_status == STORE_OK && store_success_shape
                              && !suspect_q && !local_fault_now;


    VX_de_gzip_readahead_store #(
        .ADDR_WIDTH(ADDR_WIDTH), .HBM_ADDR_WIDTH(25), .JOB_TAG_BITS(JOB_TAG_BITS),
        .GUARD_TAG_BITS(GUARD_TAG_BITS), .READ_TAG(SOURCE_READ_TAG)
    ) u_store (
        .clk, .reset, .cmd_valid(store_cmd_valid), .cmd_ready(store_cmd_ready), .cmd_tag(rsp_tag),
        .cmd_base(base_q), .cmd_bytes(input_bytes_q), .cmd_window_base(window_base_q),
        .cmd_window_end(window_end_q), .cmd_dst_addr(lease_intermediate_addr),
        .cmd_dst_window_base(dst_window_base_q), .cmd_dst_window_end(dst_window_end_q),
        .rd_req_valid(guard_req_valid[1:0]), .rd_req_ready(guard_req_ready[1:0]),
        .rd_req_op(guard_req_op[1:0]), .rd_req_beat(guard_req_beat[1:0]), .rd_req_tag(guard_req_tag[1:0]),
        .rd_req_data(guard_req_data[1:0]), .rd_req_strobe(guard_req_strobe[1:0]),
        .rd_rsp_valid(guard_rsp_valid[1:0]), .rd_rsp_ready(guard_rsp_ready[1:0]),
        .rd_rsp_op(guard_rsp_op[1:0]), .rd_rsp_tag(guard_rsp_tag[1:0]), .rd_rsp_data(guard_rsp_data[1:0]),
        .rd_rsp_corrected(guard_rsp_corrected[1:0]), .rd_rsp_error(guard_rsp_error[1:0]),
        .wr_req_valid(guard_req_valid[2]), .wr_req_ready(guard_req_ready[2]), .wr_req_op(guard_req_op[2]),
        .wr_req_beat(guard_req_beat[2]), .wr_req_tag(guard_req_tag[2]), .wr_req_data(guard_req_data[2]),
        .wr_req_strobe(guard_req_strobe[2]), .wr_rsp_valid(guard_rsp_valid[2]),
        .wr_rsp_ready(guard_rsp_ready[2]), .wr_rsp_op(guard_rsp_op[2]), .wr_rsp_tag(guard_rsp_tag[2]),
        .wr_rsp_data(guard_rsp_data[2]), .wr_rsp_corrected(guard_rsp_corrected[2]),
        .wr_rsp_error(guard_rsp_error[2]), .rsp_valid(store_rsp_valid), .rsp_ready(store_rsp_ready),
        .rsp_tag(store_rsp_tag), .rsp_status(store_rsp_status), .rsp_verify_valid(store_rsp_verify_valid),
        .rsp_verify_status(store_rsp_verify_status), .rsp_source_valid(store_rsp_source_valid),
        .rsp_source_status(store_rsp_source_status), .rsp_source_bytes(store_rsp_source_bytes),
        .rsp_source_prefix_corrected(store_rsp_source_prefix_corrected),
        .rsp_gzip_valid(store_rsp_gzip_valid), .rsp_gzip_status(store_rsp_gzip_status),
        .rsp_raw_error(store_rsp_raw_error), .rsp_staged_bytes(store_rsp_staged_bytes),
        .rsp_committed_bytes(store_rsp_committed_bytes),
        .rd_guard_protocol_fault(source_guard_protocol_fault), .source_protocol_fault,
        .verify_protocol_fault, .store_protocol_fault
    );

    VX_dxa_v2_guarded_cta_service #(
        .ADDR_WIDTH(ADDR_WIDTH), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH), .DIM_WIDTH(DIM_WIDTH),
        .NUM_CTA(NUM_CTA), .TAG_WIDTH(JOB_TAG_BITS), .DE_HISTORY_BYTES(DE_HISTORY_BYTES),
        .HBM_ADDR_WIDTH(25), .HBM_DATA_BITS(512), .HBM_TAG_WIDTH(GUARD_TAG_BITS),
        .HBM_READ_TAG(CTA_READ_TAG), .LMEM_ROW_BYTES(32), .LMEM_ENDPOINT_ROWS(LMEM_ENDPOINT_ROWS)
    ) u_cta (
        .clk, .reset, .cmd_valid(cta_cmd_valid), .cmd_ready(cta_cmd_ready), .cmd_tag(rsp_tag),
        .cmd_rank(3'd1), .cmd_elem_log2(2'd2), .cmd_source_base(lease_intermediate_addr),
        .cmd_lmem_base(lmem_base_q), .cmd_shape(FIXED_SHAPE), .cmd_extent(FIXED_SHAPE), .cmd_origin('0),
        .cmd_strides(FIXED_STRIDES), .cmd_cta_mask(lease_cta_mask),
        .cmd_expected_bytes(COUNT_WIDTH'(RECORD_BYTES)), .cmd_oob_fill('0), .cmd_swizzle(2'd0),
        .cmd_im2col(1'b0), .cmd_batch('0), .cmd_step('0), .cmd_dilation('0), .cmd_pad('0),
        .cmd_decompress(1'b0), .cmd_codec(2'd0), .cmd_input_bytes(32'd0),
        .guard_req_valid(guard_req_valid[3]), .guard_req_ready(guard_req_ready[3]),
        .guard_req_op(guard_req_op[3]), .guard_req_beat(guard_req_beat[3]), .guard_req_tag(guard_req_tag[3]),
        .guard_req_data(guard_req_data[3]), .guard_req_strobe(guard_req_strobe[3]),
        .guard_rsp_valid(guard_rsp_valid[3]), .guard_rsp_ready(guard_rsp_ready[3]),
        .guard_rsp_op(guard_rsp_op[3]), .guard_rsp_tag(guard_rsp_tag[3]), .guard_rsp_data(guard_rsp_data[3]),
        .guard_rsp_corrected(guard_rsp_corrected[3]), .guard_rsp_error(guard_rsp_error[3]), .dma_bus_if,
        .cta_valid, .cta_ready, .cta_tag, .cta_outcome, .cta_bytes, .agg_valid, .agg_ready, .agg_tag,
        .agg_cta_mask, .agg_notified_mask, .agg_outcome, .agg_status, .agg_codec_status, .agg_bytes,
        .hbm_corrected_pulse(cta_hbm_corrected_pulse), .guard_protocol_fault(cta_guard_protocol_fault),
        .receiver_protocol_fault(cta_receiver_protocol_fault),
        .dispatch_protocol_fault(cta_dispatch_protocol_fault)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= S_IDLE;
            {base_q, input_bytes_q, window_base_q, window_end_q, dst_window_base_q, dst_window_end_q} <= '0;
            {lease_intermediate_addr, lease_cta_mask, lmem_base_q} <= '0;
            suspect_q <= 1'b0;
            rsp_tag <= '0;
            rsp_status <= OK;
            rsp_store_valid <= 1'b0;
            rsp_store_status <= '0;
            rsp_verify_valid <= 1'b0;
            rsp_verify_status <= '0;
            rsp_source_valid <= 1'b0;
            rsp_source_status <= '0;
            rsp_source_bytes <= '0;
            rsp_source_prefix_corrected <= 1'b0;
            rsp_gzip_valid <= 1'b0;
            rsp_gzip_status <= '0;
            rsp_raw_error <= '0;
            rsp_staged_bytes <= '0;
            rsp_committed_bytes <= '0;
            rsp_agg_valid <= 1'b0;
            rsp_agg_cta_mask <= '0;
            rsp_agg_notified_mask <= '0;
            rsp_agg_outcome <= '0;
            rsp_agg_status <= '0;
            rsp_agg_codec_status <= '0;
            rsp_agg_bytes <= '0;
            import_protocol_fault <= 1'b0;
        end else begin
            if (local_fault_now) begin
                import_protocol_fault <= 1'b1;
                if (state_q != S_IDLE && state_q != S_HELD)
                    suspect_q <= 1'b1;
            end
            if (store_rsp_fire) begin
                rsp_store_valid <= 1'b1;
                rsp_store_status <= store_rsp_status;
                rsp_verify_valid <= store_rsp_verify_valid;
                rsp_verify_status <= store_rsp_verify_status;
                rsp_source_valid <= store_rsp_source_valid;
                rsp_source_status <= store_rsp_source_status;
                rsp_source_bytes <= store_rsp_source_bytes;
                rsp_source_prefix_corrected <= store_rsp_source_prefix_corrected;
                rsp_gzip_valid <= store_rsp_gzip_valid;
                rsp_gzip_status <= store_rsp_gzip_status;
                rsp_raw_error <= store_rsp_raw_error;
                rsp_staged_bytes <= store_rsp_staged_bytes;
                rsp_committed_bytes <= store_rsp_committed_bytes;
            end
            if (agg_fire) begin
                rsp_agg_valid <= 1'b1;
                rsp_agg_cta_mask <= agg_cta_mask;
                rsp_agg_notified_mask <= agg_notified_mask;
                rsp_agg_outcome <= agg_outcome;
                rsp_agg_status <= agg_status;
                rsp_agg_codec_status <= agg_codec_status;
                rsp_agg_bytes <= agg_bytes;
            end

            case (state_q)
                S_IDLE: if (cmd_fire) begin
                    base_q <= cmd_base;
                    input_bytes_q <= cmd_bytes;
                    window_base_q <= cmd_window_base;
                    window_end_q <= cmd_window_end;
                    lease_intermediate_addr <= cmd_dst_addr;
                    dst_window_base_q <= cmd_dst_window_base;
                    dst_window_end_q <= cmd_dst_window_end;
                    lmem_base_q <= cmd_lmem_base;
                    lease_cta_mask <= cmd_cta_mask;
                    suspect_q <= local_fault_now;
                    rsp_tag <= cmd_tag;
                    rsp_status <= target_ok ? OK : BAD_TARGET;
                    rsp_store_valid <= 1'b0;
                    rsp_store_status <= '0;
                    rsp_verify_valid <= 1'b0;
                    rsp_verify_status <= '0;
                    rsp_source_valid <= 1'b0;
                    rsp_source_status <= '0;
                    rsp_source_bytes <= '0;
                    rsp_source_prefix_corrected <= 1'b0;
                    rsp_gzip_valid <= 1'b0;
                    rsp_gzip_status <= '0;
                    rsp_raw_error <= '0;
                    rsp_staged_bytes <= '0;
                    rsp_committed_bytes <= '0;
                    rsp_agg_valid <= 1'b0;
                    rsp_agg_cta_mask <= '0;
                    rsp_agg_notified_mask <= '0;
                    rsp_agg_outcome <= '0;
                    rsp_agg_status <= '0;
                    rsp_agg_codec_status <= '0;
                    rsp_agg_bytes <= '0;
                    state_q <= target_ok ? S_STORE_OFFER : S_HELD;
                end
                S_STORE_OFFER: if (store_cmd_fire)
                    state_q <= S_STORE_WAIT;
                S_STORE_WAIT: if (store_rsp_fire) begin
                    if (store_committed_clean) begin
                        state_q <= S_CTA_OFFER;
                    end else begin
                        rsp_status <= (suspect_q || local_fault_now) ? PROTOCOL_FAIL : STORE_FAIL;
                        state_q <= S_HELD;
                    end
                end
                S_CTA_OFFER: if (cta_cmd_fire)
                    state_q <= S_CTA_WAIT;
                S_CTA_WAIT: if (agg_fire) begin
                    // Keep the true aggregate and HBM commit even on a
                    // partial CTA failure. There is no synthetic retirement.
                    rsp_status <= (suspect_q || local_fault_now) ? PROTOCOL_FAIL
                                : agg_outcome == CTA_OK ? OK : CTA_FAIL;
                    state_q <= S_HELD;
                end
                S_HELD: if (rsp_fire)
                    state_q <= S_IDLE;
                S_QUARANTINE: begin end
                default: begin
                    import_protocol_fault <= 1'b1;
                    state_q <= S_QUARANTINE;
                end
            endcase
        end
    end

`ifndef SYNTHESIS
    initial begin
        if (ADDR_WIDTH < 32 || ADDR_WIDTH > 48 || LMEM_ADDR_WIDTH < 7 || LMEM_ADDR_WIDTH > 30
            || (NUM_CTA != 1 && NUM_CTA != 3 && NUM_CTA != 8) || JOB_TAG_BITS < 1
            || (GUARD_TAG_BITS != 7 && GUARD_TAG_BITS != 8)
            || LMEM_ENDPOINT_ROWS < 2 || LMEM_ENDPOINT_ROWS > (1 << (LMEM_ADDR_WIDTH - 5)))
            $fatal(1, "VX_dxa_v2_gzip_readahead_cta_import: unsupported guard or endpoint geometry");
    end
`endif

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        cmd_fire && !target_ok |=> rsp_valid && rsp_status == BAD_TARGET
        && !store_cmd_valid && !cta_cmd_valid);
    assert property (@(posedge clk) disable iff (reset)
        $rose(cta_cmd_valid) |-> $past(store_committed_clean));
    assert property (@(posedge clk) disable iff (reset)
        cta_cmd_valid |-> rsp_store_valid && rsp_store_status == STORE_OK && rsp_committed_bytes == RECORD_BYTES);
    assert property (@(posedge clk) disable iff (reset)
        cta_cmd_valid && !cta_cmd_ready |=> cta_cmd_valid
        && $stable({rsp_tag, lease_intermediate_addr, lmem_base_q, lease_cta_mask}));
    assert property (@(posedge clk) disable iff (reset)
        $rose(rsp_agg_valid) |-> $past(agg_fire));
    assert property (@(posedge clk) disable iff (reset)
        state_q == S_CTA_WAIT && !agg_fire |=> state_q == S_CTA_WAIT);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid |-> lease_valid && !cmd_ready);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_status == OK |-> rsp_store_valid && rsp_committed_bytes == RECORD_BYTES
        && rsp_agg_valid && rsp_agg_outcome == CTA_OK);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid && $stable({
            rsp_tag, rsp_status, rsp_store_valid, rsp_store_status, rsp_verify_valid, rsp_verify_status,
            rsp_source_valid, rsp_source_status, rsp_source_bytes, rsp_source_prefix_corrected,
            rsp_gzip_valid, rsp_gzip_status, rsp_raw_error, rsp_staged_bytes, rsp_committed_bytes,
            rsp_agg_valid, rsp_agg_cta_mask, rsp_agg_notified_mask, rsp_agg_outcome, rsp_agg_status,
            rsp_agg_codec_status, rsp_agg_bytes}));
`endif
endmodule

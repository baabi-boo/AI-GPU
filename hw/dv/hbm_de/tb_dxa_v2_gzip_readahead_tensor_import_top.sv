// SPDX-License-Identifier: Apache-2.0
//
`include "VX_define.vh"
// Two source clients, store, immutable metadata fetch, and CTA payload on
// one real SECDED guard. Each selected CTA owns a direct stock LMEM endpoint.
module tb_dxa_v2_gzip_readahead_tensor_import_top
    import VX_gpu_pkg::*;
(
    input  wire         clk,
    input  wire         reset,
    input  wire         cmd_valid,
    output wire         cmd_ready,
    input  wire [7:0]   cmd_tag,
    input  wire [31:0]  cmd_base,
    input  wire [31:0]  cmd_bytes,
    input  wire [31:0]  cmd_window_base,
    input  wire [31:0]  cmd_window_end,
    input  wire [31:0]  cmd_dst_addr,
    input  wire [31:0]  cmd_dst_window_base,
    input  wire [31:0]  cmd_dst_window_end,
    input  wire [12:0]  cmd_lmem_base,
    input  wire [13:0]  cmd_lmem_window_base,
    input  wire [13:0]  cmd_lmem_window_end,
    input  wire [2:0]   cmd_cta_mask,
    input  wire [31:0]  cmd_desc_addr,
    input  wire [31:0]  cmd_desc_window_base,
    input  wire [31:0]  cmd_desc_window_end,
    input  wire         fetch_terminal_allow,
    input  wire         aggregate_terminal_allow,

    output wire         rsp_valid,
    input  wire         rsp_ready,
    output wire [7:0]   rsp_tag,
    output wire [2:0]   rsp_status,
    output wire         rsp_store_valid,
    output wire [2:0]   rsp_store_status,
    output wire [6:0]   rsp_committed_bytes,
    output wire         rsp_verify_valid,
    output wire [1:0]   rsp_verify_status,
    output wire         rsp_source_valid,
    output wire [1:0]   rsp_source_status,
    output wire [31:0]  rsp_source_bytes,
    output wire         rsp_source_prefix_corrected,
    output wire         rsp_gzip_valid,
    output wire [2:0]   rsp_gzip_status,
    output wire [2:0]   rsp_raw_error,
    output wire [6:0]   rsp_staged_bytes,
    output wire         rsp_fetch_valid,
    output wire [2:0]   rsp_fetch_status,
    output wire [1:0]   rsp_fetch_meta_beats,
    output wire         rsp_fetch_corrected,
    output wire         rsp_agg_valid,
    output wire [2:0]   rsp_agg_cta_mask,
    output wire [2:0]   rsp_agg_notified_mask,
    output wire [1:0]   rsp_agg_outcome,
    output wire [3:0]   rsp_agg_status,
    output wire [2:0]   rsp_agg_codec_status,
    output wire [13:0]  rsp_agg_bytes [3],
    output wire         lease_valid,
    output wire [7:0]   lease_tag,
    output wire [31:0]  lease_intermediate_addr,
    output wire [2:0]   lease_cta_mask,
    output wire [31:0]  lease_desc_addr,
    output wire         lease_child_admitted,

    output wire [1:0]   source_guard_protocol_fault,
    output wire         source_protocol_fault,
    output wire         verify_protocol_fault,
    output wire         store_protocol_fault,
    output wire         fetch_protocol_fault,
    output wire         cta_guard_protocol_fault,
    output wire         cta_receiver_protocol_fault,
    output wire         cta_dispatch_protocol_fault,
    output wire         cta_hbm_corrected_pulse,
    output wire         import_protocol_fault,
    output wire         backend_guard_protocol_fault,

    output wire         store_cmd_valid,
    output wire         store_cmd_ready,
    output wire [7:0]   store_cmd_tag,
    output wire [31:0]  store_cmd_source,
    output wire [31:0]  store_cmd_dst,
    output wire         store_rsp_valid,
    output wire         store_rsp_ready,
    output wire [7:0]   store_rsp_tag,
    output wire [2:0]   store_rsp_status,
    output wire [6:0]   store_rsp_committed_bytes,
    output wire         fetch_cmd_valid,
    output wire         fetch_cmd_ready,
    output wire [7:0]   fetch_cmd_tag,
    output wire [31:0]  fetch_cmd_addr,
    output wire [31:0]  fetch_cmd_window_base,
    output wire [31:0]  fetch_cmd_window_end,
    output wire [31:0]  fetch_payload_base,
    output wire [31:0]  fetch_payload_end,
    output wire         fetch_rsp_valid,
    output wire         fetch_rsp_ready,
    output wire [7:0]   fetch_rsp_tag,
    output wire [2:0]   fetch_rsp_status,
    output wire [1:0]   fetch_rsp_meta_beats,
    output wire         fetch_rsp_corrected,

    output wire         cta_cmd_valid,
    output wire         cta_cmd_ready,
    output wire [7:0]   cta_cmd_tag,
    output wire [31:0]  cta_cmd_source,
    output wire [12:0]  cta_cmd_lmem,
    output wire [2:0]   cta_cmd_mask,
    output wire [2:0]   cta_cmd_rank,
    output wire [1:0]   cta_cmd_elem_log2,
    output wire [7:0]   cta_cmd_shape0,
    output wire [7:0]   cta_cmd_extent0,
    output wire [31:0]  cta_cmd_stride0,
    output wire [13:0]  cta_cmd_expected,
    output wire         cta_cmd_tensor,

    output wire         payload_req_valid,
    output wire         payload_req_ready,
    output wire [31:0]  payload_req_addr,
    output wire [1:0]   payload_req_size,
    output wire         payload_rsp_valid,
    output wire         payload_rsp_ready,
    output wire [63:0]  payload_rsp_data,
    output wire         payload_rsp_error,
    output wire [2:0]   cta_valid,
    input  wire [2:0]   cta_ready,
    output wire [7:0]   cta_tag [3],
    output wire [1:0]   cta_outcome [3],
    output wire [13:0]  cta_bytes [3],
    output wire         agg_valid,
    output wire         agg_ready,
    output wire [7:0]   agg_tag,
    output wire [2:0]   agg_cta_mask,
    output wire [2:0]   agg_notified_mask,
    output wire [1:0]   agg_outcome,
    output wire [3:0]   agg_status,
    output wire [2:0]   agg_codec_status,
    output wire [13:0]  agg_bytes [3],
    output wire         commit_valid,
    output wire         commit_ready,
    output wire [1:0]   commit_id,
    output wire         commit_error,

    output wire [2:0]   bank_valid,
    output wire [2:0]   bank_ready,
    output wire [2:0]   bank_fire,
    output wire [6:0]   bank_row [3],
    output wire [31:0]  bank_strb [3],
    output wire [255:0] bank_data [3],
    output wire [3:0]   bank_write_mask [3],
    input  wire [2:0]   lsu_valid,
    output wire [2:0]   lsu_ready,
    input  wire         lsu_write,
    input  wire [6:0]   lsu_row,
    input  wire [7:0]   lsu_tag,
    input  wire [255:0] lsu_wdata,
    output wire [2:0]   lsu_rsp_valid,
    input  wire [2:0]   lsu_rsp_ready,
    output wire [7:0]   lsu_rsp_tag [3],
    output wire [3:0]   lsu_rsp_mask [3],
    output wire [255:0] lsu_rsp_data [3],

    output wire         read_req_valid,
    output wire         read_req_ready,
    output wire [31:0]  read_req_addr,
    output wire [1:0]   read_req_size,
    output wire         read_req_tag,
    output wire         read_rsp_valid,
    output wire         read_rsp_ready,
    output wire         read_rsp_tag,
    output wire [63:0]  read_rsp_data,
    output wire         read_rsp_corrected,
    output wire         read_rsp_error,
    output wire [1:0]   reader_slot_busy,

    output wire [1:0]   child_req_valid,
    output wire [1:0]   child_req_ready,
    output wire [31:0]  child_req_addr [2],
    output wire [1:0]   child_req_size [2],
    output wire [1:0]   child_rsp_valid,
    output wire [1:0]   child_rsp_ready,
    output wire [63:0]  child_rsp_data [2],
    output wire [1:0]   child_rsp_corrected,
    output wire [1:0]   child_rsp_error,

    output wire [4:0]   guard_req_valid,
    output wire [4:0]   guard_req_ready,
    output wire [1:0]   guard_req_op [5],
    output wire [24:0]  guard_req_beat [5],
    output wire [7:0]   guard_req_tag [5],
    output wire [511:0] guard_req_data [5],
    output wire [63:0]  guard_req_strobe [5],
    output wire [4:0]   guard_rsp_valid,
    output wire [4:0]   guard_rsp_ready,
    output wire [1:0]   guard_rsp_op [5],
    output wire [7:0]   guard_rsp_tag [5],
    output wire [511:0] guard_rsp_data [5],
    output wire [4:0]   guard_rsp_corrected,
    output wire [4:0]   guard_rsp_error,

    output wire         native_req_valid,
    output wire         native_req_ready,
    output wire         native_req_write,
    output wire [24:0]  native_req_beat,
    output wire [7:0]   native_req_tag,
    output wire [511:0] native_req_data,
    output wire         native_rsp_valid,
    output wire         native_rsp_ready,
    output wire         native_rsp_write,
    output wire [7:0]   native_rsp_tag,
    output wire [511:0] native_rsp_data,
    output wire         native_rsp_corrected,
    output wire         native_rsp_error,

    output wire [1:0]   phy_cmd_valid,
    input  wire [1:0]   phy_cmd_ready,
    output wire [2:0]   phy_cmd_op [2],
    output wire [2:0]   phy_cmd_bank [2],
    output wire [14:0]  phy_cmd_row [2],
    output wire [5:0]   phy_cmd_col [2],
    output wire [5:0]   phy_cmd_token [2],
    output wire [575:0] phy_cmd_wcode [2],
    input  wire [1:0]   phy_cpl_valid,
    output wire [1:0]   phy_cpl_ready,
    input  wire [5:0]   phy_cpl_token [2],
    input  wire [575:0] phy_cpl_rcode [2],
    input  wire [1:0]   phy_cpl_error,
    output wire [1:0]   refresh_overdue,
    output wire [1:0]   phy_protocol_fault
);
    localparam int DMA_TAG_W = UUID_WIDTH + 1;
    VX_mem_bus_if #(.DATA_SIZE(32), .TAG_WIDTH(DMA_TAG_W), .ADDR_WIDTH(7)) dma_ports[3]();
    wire [2:0][7:0] cta_tag_p;
    wire [2:0][1:0] cta_outcome_p;
    wire [2:0][13:0] cta_bytes_p, rsp_agg_bytes_p;
    wire [4:0][1:0] req_ops, rsp_ops;
    wire [4:0][24:0] req_beats;
    wire [4:0][7:0] req_tags, rsp_tags;
    wire [4:0][511:0] req_data, rsp_data_full;
    wire [4:0][63:0] req_strobes;

    VX_dxa_v2_gzip_readahead_tensor_import #(
        .ADDR_WIDTH(32), .LMEM_ADDR_WIDTH(13), .DIM_WIDTH(8), .NUM_CTA(3), .JOB_TAG_BITS(8), .GUARD_TAG_BITS(8),
        .LMEM_ENDPOINT_ROWS(128), .DE_HISTORY_BYTES(512), .SOURCE_READ_TAG(8'hd0), .CTA_READ_TAG(8'hd1)
    ) u_dut (
        .clk, .reset, .cmd_valid, .cmd_ready, .cmd_tag, .cmd_base, .cmd_bytes,
        .cmd_window_base, .cmd_window_end, .cmd_dst_addr, .cmd_dst_window_base, .cmd_dst_window_end,
        .cmd_lmem_base, .cmd_lmem_window_base, .cmd_lmem_window_end, .cmd_cta_mask,
        .cmd_desc_addr, .cmd_desc_window_base, .cmd_desc_window_end, .fetch_terminal_allow, .aggregate_terminal_allow,
        .guard_req_valid, .guard_req_ready, .guard_req_op(req_ops), .guard_req_beat(req_beats),
        .guard_req_tag(req_tags), .guard_req_data(req_data), .guard_req_strobe(req_strobes),
        .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op(rsp_ops), .guard_rsp_tag(rsp_tags),
        .guard_rsp_data(rsp_data_full), .guard_rsp_corrected, .guard_rsp_error,
        .dma_bus_if(dma_ports), .cta_valid, .cta_ready, .cta_tag(cta_tag_p),
        .cta_outcome(cta_outcome_p), .cta_bytes(cta_bytes_p),
        .rsp_valid, .rsp_ready, .rsp_tag, .rsp_status, .rsp_store_valid, .rsp_store_status,
        .rsp_committed_bytes, .rsp_verify_valid, .rsp_verify_status, .rsp_source_valid, .rsp_source_status,
        .rsp_source_bytes, .rsp_source_prefix_corrected, .rsp_gzip_valid, .rsp_gzip_status, .rsp_raw_error,
        .rsp_staged_bytes, .rsp_fetch_valid, .rsp_fetch_status, .rsp_fetch_meta_beats, .rsp_fetch_corrected,
        .rsp_agg_valid, .rsp_agg_cta_mask, .rsp_agg_notified_mask, .rsp_agg_outcome,
        .rsp_agg_status, .rsp_agg_codec_status, .rsp_agg_bytes(rsp_agg_bytes_p),
        .lease_valid, .lease_tag, .lease_intermediate_addr, .lease_cta_mask, .lease_desc_addr, .lease_child_admitted,
        .source_guard_protocol_fault, .source_protocol_fault, .verify_protocol_fault, .store_protocol_fault, .fetch_protocol_fault,
        .cta_guard_protocol_fault, .cta_receiver_protocol_fault, .cta_dispatch_protocol_fault,
        .cta_hbm_corrected_pulse, .import_protocol_fault
    );
    for (genvar p = 0; p < 5; ++p) begin : g_monitor
        assign guard_req_op[p] = req_ops[p];
        assign guard_req_beat[p] = req_beats[p];
        assign guard_req_tag[p] = req_tags[p];
        assign guard_req_data[p] = req_data[p];
        assign guard_req_strobe[p] = req_strobes[p];
        assign rsp_ops[p] = guard_rsp_op[p];
        assign rsp_tags[p] = guard_rsp_tag[p];
        assign rsp_data_full[p] = guard_rsp_data[p];

        if (p < 2) begin : g_read_child
            assign child_req_valid[p] = u_dut.u_store.u_verify.u_feed.u_reads.g_slot[p].u_read.dxa_req_valid;
            assign child_req_ready[p] = u_dut.u_store.u_verify.u_feed.u_reads.g_slot[p].u_read.dxa_req_ready;
            assign child_req_addr[p] = u_dut.u_store.u_verify.u_feed.u_reads.g_slot[p].u_read.dxa_req_addr;
            assign child_req_size[p] = u_dut.u_store.u_verify.u_feed.u_reads.g_slot[p].u_read.dxa_req_size;
            assign child_rsp_valid[p] = u_dut.u_store.u_verify.u_feed.u_reads.g_slot[p].u_read.dxa_rsp_valid;
            assign child_rsp_ready[p] = u_dut.u_store.u_verify.u_feed.u_reads.g_slot[p].u_read.dxa_rsp_ready;
            assign child_rsp_data[p] = u_dut.u_store.u_verify.u_feed.u_reads.g_slot[p].u_read.dxa_rsp_data;
            assign child_rsp_corrected[p] = u_dut.u_store.u_verify.u_feed.u_reads.g_slot[p].u_read.dxa_rsp_corrected;
            assign child_rsp_error[p] = u_dut.u_store.u_verify.u_feed.u_reads.g_slot[p].u_read.dxa_rsp_error;
        end
    end

    VX_hbm3e_guarded_top #(.CLIENTS(5), .CLIENT_TAG_BITS(8)) u_memory (
        .clk, .reset, .req_valid(guard_req_valid), .req_ready(guard_req_ready),
        .req_op(guard_req_op), .req_beat(guard_req_beat), .req_tag(guard_req_tag),
        .req_data(guard_req_data), .req_strobe(guard_req_strobe),
        .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready),
        .rsp_op(guard_rsp_op), .rsp_tag(guard_rsp_tag), .rsp_data(guard_rsp_data),
        .rsp_corrected(guard_rsp_corrected), .rsp_error(guard_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row,
        .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready,
        .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue,
        .phy_protocol_fault, .guard_protocol_fault(backend_guard_protocol_fault)
    );

    assign store_cmd_valid = u_dut.u_store.cmd_valid;
    assign store_cmd_ready = u_dut.u_store.cmd_ready;
    assign store_cmd_tag = u_dut.u_store.cmd_tag;
    assign store_cmd_source = u_dut.u_store.cmd_base;
    assign store_cmd_dst = u_dut.u_store.cmd_dst_addr;
    assign store_rsp_valid = u_dut.u_store.rsp_valid;
    assign store_rsp_ready = u_dut.u_store.rsp_ready;
    assign store_rsp_tag = u_dut.u_store.rsp_tag;
    assign store_rsp_status = u_dut.u_store.rsp_status;
    assign store_rsp_committed_bytes = u_dut.u_store.rsp_committed_bytes;

    assign fetch_cmd_valid = u_dut.u_fetch.fetch_valid;
    assign fetch_cmd_ready = u_dut.u_fetch.fetch_ready;
    assign fetch_cmd_tag = u_dut.u_fetch.fetch_tag;
    assign fetch_cmd_addr = u_dut.u_fetch.fetch_desc_addr;
    assign fetch_cmd_window_base = u_dut.u_fetch.fetch_desc_window_base;
    assign fetch_cmd_window_end = u_dut.u_fetch.fetch_desc_window_end;
    assign fetch_payload_base = u_dut.u_fetch.fetch_payload_window_base;
    assign fetch_payload_end = u_dut.u_fetch.fetch_payload_window_end;
    assign fetch_rsp_valid = u_dut.u_fetch.fetch_rsp_valid;
    assign fetch_rsp_ready = u_dut.u_fetch.fetch_rsp_ready;
    assign fetch_rsp_tag = u_dut.u_fetch.fetch_rsp_tag;
    assign fetch_rsp_status = u_dut.u_fetch.fetch_rsp_status;
    assign fetch_rsp_meta_beats = u_dut.u_fetch.fetch_rsp_meta_beats;
    assign fetch_rsp_corrected = u_dut.u_fetch.fetch_rsp_corrected;

    assign cta_cmd_valid = u_dut.u_cta.cmd_valid;
    assign cta_cmd_ready = u_dut.u_cta.cmd_ready;
    assign cta_cmd_tag = u_dut.u_cta.cmd_tag;
    assign cta_cmd_source = u_dut.u_cta.cmd_source_base;
    assign cta_cmd_lmem = u_dut.u_cta.cmd_lmem_base;
    assign cta_cmd_mask = u_dut.u_cta.cmd_cta_mask;
    assign cta_cmd_rank = u_dut.u_cta.cmd_rank;
    assign cta_cmd_elem_log2 = u_dut.u_cta.cmd_elem_log2;
    assign cta_cmd_shape0 = u_dut.u_cta.cmd_shape[0];
    assign cta_cmd_extent0 = u_dut.u_cta.cmd_extent[0];
    assign cta_cmd_stride0 = u_dut.u_cta.cmd_strides[0];
    assign cta_cmd_expected = u_dut.u_cta.cmd_expected_bytes;
    assign cta_cmd_tensor = !u_dut.u_cta.cmd_decompress && u_dut.u_cta.cmd_im2col
                         && u_dut.u_cta.cmd_swizzle == 1 && u_dut.u_cta.cmd_origin == 0
                         && u_dut.u_cta.cmd_shape == 40'h0002020202
                         && u_dut.u_cta.cmd_extent == 40'h0301010202
                         && u_dut.u_cta.cmd_strides[1] == 8 && u_dut.u_cta.cmd_strides[2] == 16
                         && u_dut.u_cta.cmd_strides[3] == 32 && u_dut.u_cta.cmd_strides[4] == 0
                         && u_dut.u_cta.cmd_batch == 1 && u_dut.u_cta.cmd_pad == 16'h0100
                         && u_dut.u_cta.cmd_step == 16'h0101 && u_dut.u_cta.cmd_dilation == 16'h0101
                         && u_dut.u_cta.cmd_oob_fill == 64'h88776655a1b2c3d4
                         && u_dut.u_cta.cmd_codec == 0 && u_dut.u_cta.cmd_input_bytes == 0;

    assign payload_req_valid = u_dut.u_cta.u_hbm.gmem_req_valid;
    assign payload_req_ready = u_dut.u_cta.u_hbm.gmem_req_ready;
    assign payload_req_addr = u_dut.u_cta.u_hbm.gmem_req_addr;
    assign payload_req_size = u_dut.u_cta.u_hbm.gmem_req_size;
    assign payload_rsp_valid = u_dut.u_cta.u_hbm.gmem_rsp_valid;
    assign payload_rsp_ready = u_dut.u_cta.u_hbm.gmem_rsp_ready;
    assign payload_rsp_data = u_dut.u_cta.u_hbm.gmem_rsp_data;
    assign payload_rsp_error = u_dut.u_cta.u_hbm.gmem_rsp_error;

    assign agg_valid = u_dut.u_cta.agg_valid;
    assign agg_ready = u_dut.u_cta.agg_ready;
    assign agg_tag = u_dut.u_cta.agg_tag;
    assign agg_cta_mask = u_dut.u_cta.agg_cta_mask;
    assign agg_notified_mask = u_dut.u_cta.agg_notified_mask;
    assign agg_outcome = u_dut.u_cta.agg_outcome;
    assign agg_status = u_dut.u_cta.agg_status;
    assign agg_codec_status = u_dut.u_cta.agg_codec_status;
    assign commit_valid = u_dut.u_cta.row_commit_valid;
    assign commit_ready = u_dut.u_cta.row_commit_ready;
    assign commit_id = u_dut.u_cta.row_commit_id;
    assign commit_error = u_dut.u_cta.row_commit_error;

    assign read_req_valid = u_dut.u_store.u_verify.u_feed.u_reads.req_valid;
    assign read_req_ready = u_dut.u_store.u_verify.u_feed.u_reads.req_ready;
    assign read_req_addr = u_dut.u_store.u_verify.u_feed.u_reads.req_addr;
    assign read_req_size = u_dut.u_store.u_verify.u_feed.u_reads.req_size;
    assign read_req_tag = u_dut.u_store.u_verify.u_feed.u_reads.req_tag;
    assign read_rsp_valid = u_dut.u_store.u_verify.u_feed.u_reads.rsp_valid;
    assign read_rsp_ready = u_dut.u_store.u_verify.u_feed.u_reads.rsp_ready;
    assign read_rsp_tag = u_dut.u_store.u_verify.u_feed.u_reads.rsp_tag;
    assign read_rsp_data = u_dut.u_store.u_verify.u_feed.u_reads.rsp_data;
    assign read_rsp_corrected = u_dut.u_store.u_verify.u_feed.u_reads.rsp_corrected;
    assign read_rsp_error = u_dut.u_store.u_verify.u_feed.u_reads.rsp_error;
    assign reader_slot_busy = u_dut.u_store.u_verify.u_feed.u_reads.slot_busy;







    assign native_req_valid = u_memory.native_req_valid;
    assign native_req_ready = u_memory.native_req_ready;
    assign native_req_write = u_memory.native_req_write;
    assign native_req_beat = u_memory.native_req_beat;
    assign native_req_tag = u_memory.native_req_tag;
    assign native_req_data = u_memory.native_req_data;
    assign native_rsp_valid = u_memory.native_rsp_valid;
    assign native_rsp_ready = u_memory.native_rsp_ready;
    assign native_rsp_write = u_memory.native_rsp_write;
    assign native_rsp_tag = u_memory.native_rsp_tag;
    assign native_rsp_data = u_memory.native_rsp_data;
    assign native_rsp_corrected = u_memory.native_rsp_corrected;
    assign native_rsp_error = u_memory.native_rsp_error;
    for (genvar i = 0; i < 3; ++i) begin : g_cta
        VX_lsu_mem_if #(.NUM_LANES(4), .DATA_SIZE(8), .TAG_WIDTH(8), .ADDR_WIDTH(9)) lsu_port[1]();
        VX_lmem_unit #(
            .SIZE(4096), .NUM_BLOCKS(1), .NUM_LANES(4), .NUM_BANKS(4), .WORD_SIZE(8),
            .ADDR_WIDTH(9), .TAG_WIDTH(8), .DMA_ENABLE(1), .DMA_TAG_WIDTH(DMA_TAG_W), .AMO_ENABLE(0)
        ) u_lmem (
            .clk, .reset,
`ifdef PERF_ENABLE
            `UNUSED_PIN (lmem_perf),
`endif
            .lsu_mem_if(lsu_port), .dma_bus_if(dma_ports[i])
        );
        assign cta_tag[i] = cta_tag_p[i];
        assign cta_outcome[i] = cta_outcome_p[i];
        assign cta_bytes[i] = cta_bytes_p[i];
        assign agg_bytes[i] = u_dut.u_cta.agg_bytes[i];
        assign rsp_agg_bytes[i] = rsp_agg_bytes_p[i];
        assign bank_valid[i] = dma_ports[i].req_valid;
        assign bank_ready[i] = dma_ports[i].req_ready;
        assign bank_fire[i] = u_lmem.dma_fire;
        assign bank_row[i] = dma_ports[i].req_data.addr;
        assign bank_strb[i] = dma_ports[i].req_data.byteen;
        assign bank_data[i] = dma_ports[i].req_data.data;

        assign lsu_port[0].req_valid = lsu_valid[i];
        assign lsu_port[0].req_data.rw = lsu_write;
        assign lsu_port[0].req_data.mask = '1;
        assign lsu_port[0].req_data.user = '0;
        assign lsu_port[0].req_data.tag = lsu_tag;
        assign lsu_port[0].req_data.byteen = '1;
        assign lsu_port[0].req_data.data = lsu_wdata;
        assign lsu_ready[i] = lsu_port[0].req_ready;
        assign lsu_rsp_valid[i] = lsu_port[0].rsp_valid;
        assign lsu_rsp_tag[i] = lsu_port[0].rsp_data.tag;
        assign lsu_rsp_mask[i] = lsu_port[0].rsp_data.mask;
        assign lsu_rsp_data[i] = lsu_port[0].rsp_data.data;
        assign lsu_port[0].rsp_ready = lsu_rsp_ready[i];
        for (genvar bank = 0; bank < 4; ++bank) begin : g_bank
            assign lsu_port[0].req_data.addr[bank] = {lsu_row, 2'(bank)};
            assign bank_write_mask[i][bank] = u_lmem.g_data_store[bank].dma_wr_b;
        end
    end
endmodule

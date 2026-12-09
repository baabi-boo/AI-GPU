// SPDX-License-Identifier: Apache-2.0
//
// Verification-only passive shell for the optional production gzip->TMEM top.
// The PHY inputs are the normal external modeled memory boundary. All TMEM
// writer, allocator, source/codec, and SRAM observations below are read-only.
module tb_guarded_gzip_tmem_top (
    input  wire         clk,
    input  wire         reset,
    input  wire         cmd_valid,
    output wire         cmd_ready,
    input  wire [7:0]   cmd_tag,
    input  wire [47:0]  cmd_base,
    input  wire [31:0]  cmd_bytes,
    input  wire [31:0]  cmd_window_base,
    input  wire [31:0]  cmd_window_end,
    input  wire         source_terminal_allow,
    input  wire         gzip_terminal_allow,
    output wire         rsp_valid,
    input  wire         rsp_ready,
    output wire [7:0]   rsp_tag,
    output wire [2:0]   rsp_status,
    output wire         allocation_ready,
    output wire         allocation_fault,
    output wire         published,
    output wire         protocol_fault,
    input  wire         ld_valid,
    output wire         ld_ready,
    input  wire [7:0]   ld_tag,
    input  wire [6:0]   ld_row,
    input  wire [8:0]   ld_col,
    output wire         ld_rsp_valid,
    input  wire         ld_rsp_ready,
    output wire [7:0]   ld_rsp_tag,
    output wire [2:0]   ld_rsp_status,
    output wire [63:0]  ld_rsp_data [8],
    output wire [7:0]   ld_rsp_lane_mask,
    output wire         ld_rsp_last,
    output wire         ld_rsp_ecc_ce,
    output wire         ld_rsp_ecc_ue,

    output wire [1:0]   guard_protocol_fault,
    output wire         source_protocol_fault,
    output wire         backend_guard_protocol_fault,
    output wire [1:0]   guard_req_valid,
    output wire [1:0]   guard_req_ready,
    output wire [1:0]   guard_req_op [2],
    output wire [24:0]  guard_req_beat [2],
    output wire [7:0]   guard_req_tag [2],
    output wire [511:0] guard_req_data [2],
    output wire [63:0]  guard_req_strobe [2],
    output wire [1:0]   guard_rsp_valid,
    output wire [1:0]   guard_rsp_ready,
    output wire [1:0]   guard_rsp_op [2],
    output wire [7:0]   guard_rsp_tag [2],
    output wire [511:0] guard_rsp_data [2],
    output wire [1:0]   guard_rsp_corrected,
    output wire [1:0]   guard_rsp_error,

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
    output wire [1:0]   phy_protocol_fault,

    output wire         read_req_valid,
    output wire         read_req_ready,
    output wire [47:0]  read_req_addr,
    output wire [1:0]   read_req_size,
    output wire         read_req_tag,
    output wire         read_rsp_valid,
    output wire         read_rsp_ready,
    output wire         read_rsp_tag,
    output wire [63:0]  read_rsp_data,
    output wire         read_rsp_corrected,
    output wire         read_rsp_error,

    output wire         feed_cmd_valid,
    output wire         feed_cmd_ready,
    output wire         feed_out_valid,
    output wire         feed_out_ready,
    output wire [7:0]   feed_out_data,
    output wire         feed_out_last,
    output wire         feed_rsp_valid,
    output wire         feed_rsp_ready,
    output wire [7:0]   feed_rsp_tag,
    output wire [1:0]   feed_rsp_status,
    output wire [31:0]  feed_rsp_bytes,
    output wire         feed_rsp_prefix_corrected,
    output wire         gzip_req_valid,
    output wire         gzip_req_ready,
    output wire [31:0]  gzip_req_input_bytes,
    output wire [31:0]  gzip_req_output_bytes,
    output wire         gzip_in_valid,
    output wire         gzip_in_ready,
    output wire [7:0]   gzip_in_data,
    output wire         gzip_out_valid,
    output wire         gzip_out_ready,
    output wire [7:0]   gzip_out_data,
    output wire         gzip_out_last,
    output wire         gzip_rsp_valid,
    output wire         gzip_rsp_ready,
    output wire [2:0]   gzip_rsp_status,
    output wire [2:0]   gzip_raw_error,
    output wire         gzip_trailer_fire,
    output wire         record_rsp_valid,
    output wire         record_rsp_ready,
    output wire [7:0]   record_rsp_tag,
    output wire [1:0]   record_rsp_status,
    output wire [511:0] record_rsp_record,
    output wire         record_rsp_source_valid,
    output wire [1:0]   record_rsp_source_status,
    output wire [31:0]  record_rsp_source_bytes,
    output wire         record_rsp_source_prefix_corrected,
    output wire         record_rsp_gzip_valid,
    output wire [2:0]   record_rsp_gzip_status,
    output wire [2:0]   record_rsp_raw_error,
    output wire [6:0]   record_rsp_staged_bytes,

    output wire         alloc_take,
    output wire         alloc_rsp_valid,
    output wire [2:0]   alloc_rsp_status,
    output wire [3:0]   alloc_rsp_region,
    output wire [8:0]   alloc_rsp_col,
    output wire [9:0]   alloc_rsp_cols,
    output wire [8:0]   alloc_rsp_buf_b,
    output wire         alloc_region_live,
    output wire [3:0]   alloc_region_id,
    output wire [4:0]   alloc_region_owner,
    output wire [8:0]   alloc_region_col,
    output wire [9:0]   alloc_region_cols,
    output wire [7:0]   alloc_region_rows,
    output wire [1:0]   alloc_region_swizzle,
    output wire         alloc_region_doublebuf,

    output wire         st_req_valid,
    output wire         st_req_ready,
    output wire [7:0]   st_req_tag,
    output wire [3:0]   st_req_region_id,
    output wire [4:0]   st_req_warp_id,
    output wire [6:0]   st_req_row_base,
    output wire [8:0]   st_req_col_base,
    output wire [7:0]   st_req_num_rows,
    output wire [9:0]   st_req_num_cols,
    output wire         st_req_col_major,
    output wire         st_req_cell32_mode,
    output wire [63:0]  st_req_data [8],
    output wire [7:0]   st_req_be [8],
    output wire         st_req_last,
    output wire         st_ack_valid,
    output wire         st_ack_ready,
    output wire [7:0]   st_ack_tag,
    output wire [4:0]   st_ack_warp_id,
    output wire [2:0]   st_ack_status,
    output wire [31:0]  full_write_commit_valid,
    output wire [9:0]   full_write_commit_addr [8],
    output wire [63:0]  full_write_commit_data [8],
    output wire [31:0]  import_commit_valid,
    output wire [7:0]   import_commit_take,
    output wire [7:0]   import_commit_mask,
    output wire         import_ack_paid,
    output wire [31:0]  tmem_sram_write,
    output wire [9:0]   tmem_sram_write_addr [8],
    output wire [71:0]  tmem_sram_write_code [8],
    output wire [71:0]  raw_target_row [8],
    output wire [71:0]  raw_adjacent_row [8],
    output wire [71:0]  raw_neighbor_bank,

    output wire         native_ld_valid,
    output wire         native_ld_ready,
    output wire [3:0]   native_ld_region,
    output wire [4:0]   native_ld_warp,
    output wire [7:0]   native_ld_rows,
    output wire [9:0]   native_ld_cols,
    output wire [1:0]   native_ld_elem_bytes,
    output wire         native_ld_col_major,
    output wire [4:0]   native_ld_rsp_warp,
    output wire [31:0]  tmem_sram_ld_read,
    output wire [9:0]   tmem_sram_ld_addr [8],
    output wire [31:0]  tmem_sram_ld_return,
    output wire [63:0]  tmem_sram_ld_data [8],
    output wire [31:0]  tmem_sram_ld_ce,
    output wire [31:0]  tmem_sram_ld_ue,
    output wire         tmem_bounds_fault,
    output wire         tmem_deadlock_fault
);
    wire [1:0][1:0] req_ops, rsp_ops;
    wire [1:0][24:0] req_beats;
    wire [1:0][7:0] req_tags, rsp_tags;
    wire [1:0][511:0] req_data, rsp_data_full;
    wire [1:0][63:0] req_strobes;
    wire [7:0][63:0] ld_data;
    wire VX_tmem_pkg::tmem_status_e ld_native_status;
    assign ld_rsp_status = ld_native_status;

    VX_dxa_v2_guarded_gzip_tmem_top #(
        .ADDR_WIDTH(48), .HBM_ADDR_WIDTH(25),
        .GUARD_TAG_BITS(8), .READ_TAG(8'hd0)
    ) u_dut (
        .clk, .reset, .cmd_valid, .cmd_ready, .cmd_tag, .cmd_base, .cmd_bytes,
        .cmd_window_base, .cmd_window_end, .source_terminal_allow, .gzip_terminal_allow,
        .rsp_valid, .rsp_ready, .rsp_tag, .rsp_status, .allocation_ready, .allocation_fault,
        .published, .protocol_fault, .ld_valid, .ld_ready, .ld_tag, .ld_row, .ld_col,
        .ld_rsp_valid, .ld_rsp_ready, .ld_rsp_tag, .ld_rsp_status(ld_native_status), .ld_rsp_data(ld_data),
        .ld_rsp_lane_mask, .ld_rsp_last, .ld_rsp_ecc_ce, .ld_rsp_ecc_ue,
        .guard_req_valid, .guard_req_ready, .guard_req_op(req_ops), .guard_req_beat(req_beats),
        .guard_req_tag(req_tags), .guard_req_data(req_data), .guard_req_strobe(req_strobes),
        .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op(rsp_ops), .guard_rsp_tag(rsp_tags),
        .guard_rsp_data(rsp_data_full), .guard_rsp_corrected, .guard_rsp_error,
        .guard_protocol_fault, .source_protocol_fault
    );

    for (genvar p = 0; p < 2; ++p) begin : g_guard
        assign guard_req_op[p] = req_ops[p];
        assign guard_req_beat[p] = req_beats[p];
        assign guard_req_tag[p] = req_tags[p];
        assign guard_req_data[p] = req_data[p];
        assign guard_req_strobe[p] = req_strobes[p];
        assign rsp_ops[p] = guard_rsp_op[p];
        assign rsp_tags[p] = guard_rsp_tag[p];
        assign rsp_data_full[p] = guard_rsp_data[p];
    end

    VX_hbm3e_guarded_top #(.CLIENTS(2), .CLIENT_TAG_BITS(8)) u_memory (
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

    assign read_req_valid = u_dut.u_record.u_feed.u_reads.req_valid;
    assign read_req_ready = u_dut.u_record.u_feed.u_reads.req_ready;
    assign read_req_addr = u_dut.u_record.u_feed.u_reads.req_addr;
    assign read_req_size = u_dut.u_record.u_feed.u_reads.req_size;
    assign read_req_tag = u_dut.u_record.u_feed.u_reads.req_tag;
    assign read_rsp_valid = u_dut.u_record.u_feed.u_reads.rsp_valid;
    assign read_rsp_ready = u_dut.u_record.u_feed.u_reads.rsp_ready;
    assign read_rsp_tag = u_dut.u_record.u_feed.u_reads.rsp_tag;
    assign read_rsp_data = u_dut.u_record.u_feed.u_reads.rsp_data;
    assign read_rsp_corrected = u_dut.u_record.u_feed.u_reads.rsp_corrected;
    assign read_rsp_error = u_dut.u_record.u_feed.u_reads.rsp_error;

    assign feed_cmd_valid = u_dut.u_record.u_feed.cmd_valid;
    assign feed_cmd_ready = u_dut.u_record.u_feed.cmd_ready;
    assign feed_out_valid = u_dut.u_record.u_feed.out_valid;
    assign feed_out_ready = u_dut.u_record.u_feed.out_ready;
    assign feed_out_data = u_dut.u_record.u_feed.out_data;
    assign feed_out_last = u_dut.u_record.u_feed.out_last;
    assign feed_rsp_valid = u_dut.u_record.u_feed.rsp_valid;
    assign feed_rsp_ready = u_dut.u_record.u_feed.rsp_ready;
    assign feed_rsp_tag = u_dut.u_record.u_feed.rsp_tag;
    assign feed_rsp_status = u_dut.u_record.u_feed.rsp_status;
    assign feed_rsp_bytes = u_dut.u_record.u_feed.rsp_bytes;
    assign feed_rsp_prefix_corrected = u_dut.u_record.u_feed.rsp_prefix_corrected;
    assign gzip_req_valid = u_dut.u_record.u_gzip.req_valid;
    assign gzip_req_ready = u_dut.u_record.u_gzip.req_ready;
    assign gzip_req_input_bytes = u_dut.u_record.u_gzip.req_input_bytes;
    assign gzip_req_output_bytes = u_dut.u_record.u_gzip.req_output_bytes;
    assign gzip_in_valid = u_dut.u_record.u_gzip.in_valid;
    assign gzip_in_ready = u_dut.u_record.u_gzip.in_ready;
    assign gzip_in_data = u_dut.u_record.u_gzip.in_data;
    assign gzip_out_valid = u_dut.u_record.u_gzip.out_valid;
    assign gzip_out_ready = u_dut.u_record.u_gzip.out_ready;
    assign gzip_out_data = u_dut.u_record.u_gzip.out_data;
    assign gzip_out_last = u_dut.u_record.u_gzip.out_last;
    assign gzip_rsp_valid = u_dut.u_record.u_gzip.rsp_valid;
    assign gzip_rsp_ready = u_dut.u_record.u_gzip.rsp_ready;
    assign gzip_rsp_status = u_dut.u_record.u_gzip.rsp_status;
    assign gzip_raw_error = u_dut.u_record.u_gzip.rsp_raw_error;
    assign gzip_trailer_fire = u_dut.u_record.u_gzip.trailer_fire;
    assign record_rsp_valid = u_dut.u_record.rsp_valid;
    assign record_rsp_ready = u_dut.u_record.rsp_ready;
    assign record_rsp_tag = u_dut.u_record.rsp_tag;
    assign record_rsp_status = u_dut.u_record.rsp_status;
    assign record_rsp_record = u_dut.u_record.rsp_record;
    assign record_rsp_source_valid = u_dut.u_record.rsp_source_valid;
    assign record_rsp_source_status = u_dut.u_record.rsp_source_status;
    assign record_rsp_source_bytes = u_dut.u_record.rsp_source_bytes;
    assign record_rsp_source_prefix_corrected = u_dut.u_record.rsp_source_prefix_corrected;
    assign record_rsp_gzip_valid = u_dut.u_record.rsp_gzip_valid;
    assign record_rsp_gzip_status = u_dut.u_record.rsp_gzip_status;
    assign record_rsp_raw_error = u_dut.u_record.rsp_raw_error;
    assign record_rsp_staged_bytes = u_dut.u_record.rsp_staged_bytes;

    assign alloc_take = u_dut.u_tmem.alloc_valid && u_dut.u_tmem.alloc_ready;
    assign alloc_rsp_valid = u_dut.u_tmem.alloc_rsp.valid;
    assign alloc_rsp_status = u_dut.u_tmem.alloc_rsp.status;
    assign alloc_rsp_region = u_dut.u_tmem.alloc_rsp.region_id;
    assign alloc_rsp_col = u_dut.u_tmem.alloc_rsp.col_offset;
    assign alloc_rsp_cols = u_dut.u_tmem.alloc_rsp.num_columns;
    assign alloc_rsp_buf_b = u_dut.u_tmem.alloc_rsp.buf_b_col_offset;
    assign alloc_region_live = u_dut.u_tmem.region_table[1].allocated;
    assign alloc_region_id = u_dut.u_tmem.region_table[1].region_id;
    assign alloc_region_owner = u_dut.u_tmem.region_table[1].owner_warp;
    assign alloc_region_col = u_dut.u_tmem.region_table[1].col_offset;
    assign alloc_region_cols = u_dut.u_tmem.region_table[1].num_columns;
    assign alloc_region_rows = u_dut.u_tmem.region_table[1].num_rows;
    assign alloc_region_swizzle = u_dut.u_tmem.region_table[1].swizzle;
    assign alloc_region_doublebuf = u_dut.u_tmem.region_table[1].double_buf_en;

    assign st_req_valid = u_dut.u_tmem.st_req_valid;
    assign st_req_ready = u_dut.u_tmem.st_req_ready;
    assign st_req_tag = u_dut.u_tmem.st_req_tag;
    assign st_req_region_id = u_dut.u_tmem.st_req_region_id;
    assign st_req_warp_id = u_dut.u_tmem.st_req_warp_id;
    assign st_req_row_base = u_dut.u_tmem.st_req_row_base;
    assign st_req_col_base = u_dut.u_tmem.st_req_col_base;
    assign st_req_num_rows = u_dut.u_tmem.st_req_num_rows;
    assign st_req_num_cols = u_dut.u_tmem.st_req_num_cols;
    assign st_req_col_major = u_dut.u_tmem.st_req_col_major;
    assign st_req_cell32_mode = u_dut.u_tmem.st_req_cell32_mode;
    assign st_req_last = u_dut.u_tmem.st_req_last;
    assign st_ack_valid = u_dut.u_tmem.st_ack_valid;
    assign st_ack_ready = u_dut.u_tmem.st_ack_ready;
    assign st_ack_tag = u_dut.u_tmem.st_ack_tag;
    assign st_ack_warp_id = u_dut.u_tmem.st_ack_warp_id;
    assign st_ack_status = u_dut.u_tmem.st_ack_status;
    assign full_write_commit_valid = u_dut.u_tmem.full_write_commit_valid;
    assign import_commit_valid = u_dut.u_import.full_write_commit_valid;
    assign import_commit_take = u_dut.u_import.write_take;
    assign import_commit_mask = u_dut.u_import.write_mask_q;
    assign import_ack_paid = u_dut.u_import.ack_paid_q;
    assign native_ld_valid = u_dut.u_tmem.ld_desc_valid;
    assign native_ld_ready = u_dut.u_tmem.ld_desc_ready;
    assign native_ld_region = u_dut.u_tmem.ld_desc_region_id;
    assign native_ld_warp = u_dut.u_tmem.ld_desc_warp_id;
    assign native_ld_rows = u_dut.u_tmem.ld_desc_num_rows;
    assign native_ld_cols = u_dut.u_tmem.ld_desc_num_cols;
    assign native_ld_elem_bytes = u_dut.u_tmem.ld_desc_elem_bytes;
    assign native_ld_col_major = u_dut.u_tmem.ld_desc_col_major;
    assign native_ld_rsp_warp = u_dut.u_tmem.ld_rsp_warp_id;
    assign tmem_bounds_fault = u_dut.u_tmem.bounds_fault_out;
    assign tmem_deadlock_fault = u_dut.u_tmem.deadlock_fault_out;

    for (genvar b = 0; b < 32; ++b) begin : g_native
        assign tmem_sram_write[b] = u_dut.u_tmem.u_bank_array.g_tmem_banks[b].u_sram_bank.sram_write_en;
        assign tmem_sram_ld_read[b] = u_dut.u_tmem.u_bank_array.g_tmem_banks[b].u_sram_bank.ram_a_rd_en;
        assign tmem_sram_ld_return[b] = u_dut.u_tmem.u_bank_array.g_tmem_banks[b].u_sram_bank.rd_a_rsp_valid;
        assign tmem_sram_ld_ce[b] = u_dut.u_tmem.u_bank_array.g_tmem_banks[b].u_sram_bank.rd_a_ecc_ce;
        assign tmem_sram_ld_ue[b] = u_dut.u_tmem.u_bank_array.g_tmem_banks[b].u_sram_bank.rd_a_ecc_ue;
        if (b < 8) begin : g_record_lanes
            assign ld_rsp_data[b] = ld_data[b];
            assign st_req_data[b] = u_dut.u_tmem.st_req_data[b];
            assign st_req_be[b] = u_dut.u_tmem.st_req_be[b];
            assign full_write_commit_addr[b] = u_dut.u_tmem.full_write_commit_addr[b];
            assign full_write_commit_data[b] = u_dut.u_tmem.full_write_commit_data[b];
            assign tmem_sram_write_addr[b] = u_dut.u_tmem.u_bank_array.g_tmem_banks[b].u_sram_bank.sram_write_addr;
            assign tmem_sram_write_code[b] = u_dut.u_tmem.u_bank_array.g_tmem_banks[b].u_sram_bank.sram_write_codeword;
            assign raw_target_row[b] = u_dut.u_tmem.u_bank_array.g_tmem_banks[b].u_sram_bank.u_sram_port_a.ram[24];
            assign raw_adjacent_row[b] = u_dut.u_tmem.u_bank_array.g_tmem_banks[b].u_sram_bank.u_sram_port_a.ram[32];
            assign tmem_sram_ld_addr[b] = u_dut.u_tmem.u_bank_array.g_tmem_banks[b].u_sram_bank.ram_a_rd_addr;
            assign tmem_sram_ld_data[b] = u_dut.u_tmem.u_bank_array.g_tmem_banks[b].u_sram_bank.rd_a_rsp_data;
        end
    end
    assign raw_neighbor_bank = u_dut.u_tmem.u_bank_array.g_tmem_banks[8].u_sram_bank.u_sram_port_a.ram[24];
endmodule

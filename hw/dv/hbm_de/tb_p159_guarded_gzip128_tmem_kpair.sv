// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module tb_p159_guarded_gzip128_tmem_kpair
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;
(
    input wire clk, reset,
    input wire alloc_valid,
    output wire alloc_ready, alloc_rsp_valid, allocation_live,
    output wire [2:0] alloc_status,
    output wire [TMEM_REGION_ID_W-1:0] alloc_region,
    output wire [TMEM_COL_W-1:0] alloc_col, alloc_buf_b,
    output wire [9:0] alloc_cols,
    input wire import_valid,
    output wire import_ready,
    input wire [7:0] import_tag,
    input wire [31:0] import_epoch, import_bytes, import_window_base, import_window_end,
    input wire [47:0] import_base,
    input wire source_terminal_allow, gzip_terminal_allow, record_terminal_allow, store_terminal_allow,
    output wire result_valid,
    input wire result_ready,
    output wire [7:0] result_tag,
    output wire [31:0] result_epoch, published_epoch,
    output wire [1:0] result_status, result_de_status, result_tmem_paid, result_row_qualified,
    output wire [2:0] result_gzip_status, result_raw_error,
    output wire [5:0] result_tmem_status,
    output wire [15:0] result_write_mask,
    output wire result_de_paid, result_source_prefix_corrected, published,
    output wire import_busy, import_parked, import_protocol_fault, model_fault,

    input wire compute_valid,
    output wire compute_ready,
    input wire [31:0] compute_epoch,
    input wire [7:0] compute_desc_id,
    input wire ld_terminal_allow, array_terminal_allow,
    output wire tile_valid,
    input wire tile_ready,
    output wire [31:0] tile_epoch,
    output wire [7:0] tile_desc_id,
    output wire [1:0] tile_status, tile_ld_paid, tile_ld_ecc_ce, tile_ld_ecc_ue, tile_uop_paid,
    output wire [5:0] tile_ld_status,
    output wire [4:0] tile_flags,
    output wire [31:0] tile_data [4][4],
    output wire tile_array_paid, compute_busy, compute_parked, compute_protocol_fault,

    output wire [1:0] phy_cmd_valid,
    input wire [1:0] phy_cmd_ready,
    output wire [2:0] phy_cmd_op [2],
    output wire [2:0] phy_cmd_bank [2],
    output wire [14:0] phy_cmd_row [2],
    output wire [5:0] phy_cmd_col [2],
    output wire [5:0] phy_cmd_token [2],
    output wire [575:0] phy_cmd_wcode [2],
    input wire [1:0] phy_cpl_valid,
    output wire [1:0] phy_cpl_ready,
    input wire [5:0] phy_cpl_token [2],
    input wire [575:0] phy_cpl_rcode [2],
    input wire [1:0] phy_cpl_error,
    output wire native_req_valid, native_req_ready, native_req_write,
    output wire [24:0] native_req_beat,
    output wire [7:0] native_req_tag,
    output wire native_rsp_valid, native_rsp_ready, native_rsp_write, native_rsp_error,
    output wire [7:0] native_rsp_tag,

    output wire de_valid, de_ready, feed_terminal_valid, feed_terminal_ready,
    output wire gzip_terminal_valid, gzip_terminal_ready,
    output wire [7:0] de_staged_bytes,
    output wire [1:0] de_status,
    output wire [63:0] de_words [16],

    output wire st_req_valid, st_req_ready, st_ack_valid, st_ack_ready,
    output wire [7:0] st_tag, st_ack_tag,
    output wire [4:0] st_ack_warp,
    output wire [2:0] st_ack_status,
    output wire [6:0] st_row,
    output wire [63:0] st_data [8],
    output wire [63:0] st_mask,
    output wire [31:0] commit_valid,
    output wire [9:0] commit_address [8],
    output wire [63:0] commit_words [8],

    output wire ld_valid, ld_ready, ld_rsp_valid, ld_rsp_ready,
    output wire [7:0] ld_tag, ld_rsp_tag,
    output wire [6:0] ld_row,
    output wire [8:0] ld_col,
    output wire [2:0] ld_rsp_status,
    output wire [63:0] ld_words [8],
    output wire [7:0] ld_lane_mask,
    output wire ld_last, ld_ecc_ce, ld_ecc_ue,
    output wire uop_valid, uop_ready, uop_first, uop_last,
    output wire [7:0] uop_desc, uop_step,
    output wire [31:0] uop_a [4][8],
    output wire [31:0] uop_b [4][8],
    output wire wb_valid, wb_ready, array_valid, array_ready,
    output wire [7:0] wb_step, wb_desc, array_desc
);
    tile_store_t st_req;
    tile_store_ack_t st_ack;
    tile_full_commit_t full_write_commit;
    tile_load_t ld_req;
    tile_load_rsp_t ld_rsp;
    tmem_alloc_rsp_t alloc_rsp;
    tmem_status_e [1:0] result_tmem_status_t, tile_ld_status_t;
    tcu_v2_fp_flags_t tile_flags_t;
    wire [3:0][3:0][31:0] tile_packed;
    wire bounds_fault, deadlock_fault;
    wire [1:0] guard_req_valid, guard_req_ready, guard_rsp_valid, guard_rsp_ready;
    wire [1:0][1:0] guard_req_op, guard_rsp_op;
    wire [1:0][24:0] guard_req_beat;
    wire [1:0][7:0] guard_req_tag, guard_rsp_tag;
    wire [1:0][511:0] guard_req_data, guard_rsp_data;
    wire [1:0][63:0] guard_req_strobe;
    wire [1:0] guard_rsp_corrected, guard_rsp_error, guard_protocol_fault, phy_protocol_fault, refresh_overdue;
    wire backend_fault, source_protocol_fault;
    wire [1:0] req_op [2], rsp_op [2];
    wire [24:0] req_beat [2];
    wire [7:0] req_tag [2], rsp_tag [2];
    wire [511:0] req_data [2], rsp_data [2];
    wire [63:0] req_strobe [2];
    for (genvar c=0;c<2;++c) begin : g_guard
        assign req_op[c]=guard_req_op[c];
        assign req_beat[c]=guard_req_beat[c];
        assign req_tag[c]=guard_req_tag[c];
        assign req_data[c]=guard_req_data[c];
        assign req_strobe[c]=guard_req_strobe[c];
        assign guard_rsp_op[c]=rsp_op[c];
        assign guard_rsp_tag[c]=rsp_tag[c];
        assign guard_rsp_data[c]=rsp_data[c];
    end
    assign alloc_rsp_valid=alloc_rsp.valid;
    assign alloc_status=alloc_rsp.status;
    assign alloc_region=alloc_rsp.region_id;
    assign alloc_col=alloc_rsp.col_offset;
    assign alloc_buf_b=alloc_rsp.buf_b_col_offset;
    assign alloc_cols=alloc_rsp.num_columns;
    assign result_tmem_status=result_tmem_status_t;
    assign tile_ld_status=tile_ld_status_t;
    assign tile_flags=tile_flags_t;
    assign model_fault=backend_fault || source_protocol_fault || bounds_fault || deadlock_fault
        || (|guard_protocol_fault) || (|phy_protocol_fault) || (|refresh_overdue);

    VX_hbm3e_guarded_top #(.CLIENTS(2), .CLIENT_TAG_BITS(8)) u_memory (
        .clk, .reset, .req_valid(guard_req_valid), .req_ready(guard_req_ready),
        .req_op, .req_beat, .req_tag, .req_data, .req_strobe,
        .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready),
        .rsp_op, .rsp_tag, .rsp_data, .rsp_corrected(guard_rsp_corrected), .rsp_error(guard_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row,
        .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready,
        .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue,
        .phy_protocol_fault, .guard_protocol_fault(backend_fault)
    );

    p159_stock_tmem_fixture u_stock (
        .clk, .reset, .alloc_valid, .alloc_ready, .alloc_rsp, .allocation_live,
        .st_req_valid, .st_req_ready, .st_req, .st_ack_valid, .st_ack_ready, .st_ack,
        .ld_valid, .ld_ready, .ld_req, .ld_rsp_valid, .ld_rsp_ready, .ld_rsp,
        .full_write_commit, .deadlock_fault_out(deadlock_fault), .bounds_fault_out(bounds_fault)
    );

    wire unused_terminal_ready;
    wire [55:0] unused_source_feed_audit;
    VX_dxa_v2_guarded_gzip128_tmem_i8_kpair u_dut (
        .source_feed_audit(unused_source_feed_audit),
        .terminal_take(1'b0),.terminal_epoch(32'b0),.terminal_ready(unused_terminal_ready),
        .clk, .reset, .allocation_live, .tmem_protocol_fault(bounds_fault || deadlock_fault),
        .import_valid, .import_ready, .import_tag, .import_epoch, .import_base, .import_bytes,
        .import_window_base, .import_window_end,
        .source_terminal_allow, .gzip_terminal_allow, .record_terminal_allow, .store_terminal_allow,
        .result_valid, .result_ready, .result_tag, .result_epoch, .result_status, .result_de_status,
        .result_de_paid, .result_gzip_status, .result_raw_error, .result_source_prefix_corrected,
        .result_tmem_paid, .result_row_qualified, .result_tmem_status(result_tmem_status_t), .result_write_mask,
        .published, .published_epoch, .import_busy, .import_parked, .import_protocol_fault,
        .guard_req_valid, .guard_req_ready, .guard_req_op, .guard_req_beat, .guard_req_tag,
        .guard_req_data, .guard_req_strobe, .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op,
        .guard_rsp_tag, .guard_rsp_data, .guard_rsp_corrected, .guard_rsp_error, .guard_protocol_fault,
        .source_protocol_fault,
        .st_req_valid, .st_req_ready, .st_req, .st_ack_valid, .st_ack_ready, .st_ack,
        .full_write_commit, .full_write_origin('0), .ld_valid, .ld_ready, .ld_req, .ld_rsp_valid, .ld_rsp_ready, .ld_rsp,
        .compute_valid, .compute_ready, .compute_epoch, .compute_desc_id, .ld_terminal_allow, .array_terminal_allow,
        .tile_valid, .tile_ready, .tile_epoch, .tile_desc_id, .tile_status, .tile_data(tile_packed), .tile_flags(tile_flags_t),
        .tile_ld_paid, .tile_ld_ecc_ce, .tile_ld_ecc_ue, .tile_uop_paid, .tile_ld_status(tile_ld_status_t),
        .tile_array_paid, .compute_busy, .compute_parked, .compute_protocol_fault
    );

    // Passive endpoints only. No observer can supply readiness or payment.
    assign native_req_valid=u_memory.native_req_valid;
    assign native_req_ready=u_memory.native_req_ready;
    assign native_req_write=u_memory.native_req_write;
    assign native_req_beat=u_memory.native_req_beat;
    assign native_req_tag=u_memory.native_req_tag;
    assign native_rsp_valid=u_memory.native_rsp_valid;
    assign native_rsp_ready=u_memory.native_rsp_ready;
    assign native_rsp_write=u_memory.native_rsp_write;
    assign native_rsp_error=u_memory.native_rsp_error;
    assign native_rsp_tag=u_memory.native_rsp_tag;
    assign de_valid=u_dut.de_valid;
    assign de_ready=u_dut.de_ready;
    assign de_staged_bytes=u_dut.de_staged_bytes;
    assign de_status=u_dut.de_status;
    assign feed_terminal_valid=u_dut.u_record.feed_rsp_valid;
    assign feed_terminal_ready=u_dut.u_record.feed_rsp_ready;
    assign gzip_terminal_valid=u_dut.u_record.gzip_rsp_valid;
    assign gzip_terminal_ready=u_dut.u_record.gzip_rsp_ready;
    for (genvar i=0;i<16;++i) begin : g_record
        assign de_words[i]=u_dut.de_record[64*i+:64];
    end
    assign st_tag=st_req.tag;
    assign st_row=st_req.row_base;
    assign st_mask=st_req.byte_en;
    assign st_ack_tag=st_ack.tag;
    assign st_ack_warp=st_ack.warp_id;
    assign st_ack_status=st_ack.status;
    assign commit_valid=full_write_commit.valid;
    assign ld_tag=ld_req.tag;
    assign ld_row=ld_req.row;
    assign ld_col=ld_req.col;
    assign ld_rsp_tag=ld_rsp.tag;
    assign ld_rsp_status=ld_rsp.status;
    assign ld_lane_mask=ld_rsp.lane_mask;
    assign ld_last=ld_rsp.last;
    assign ld_ecc_ce=ld_rsp.ecc_ce;
    assign ld_ecc_ue=ld_rsp.ecc_ue;
    for (genvar i=0;i<8;++i) begin : g_words
        assign st_data[i]=st_req.data[i];
        assign commit_address[i]=full_write_commit.addr[i];
        assign commit_words[i]=full_write_commit.data[i];
        assign ld_words[i]=ld_rsp.data[i];
    end
    assign uop_valid=u_dut.uop_valid;
    assign uop_ready=u_dut.uop_ready;
    assign uop_desc=u_dut.uop.desc_id;
    assign uop_step=u_dut.uop.step_k;
    assign uop_first=u_dut.uop.is_first_k;
    assign uop_last=u_dut.uop.is_last_k;
    assign wb_valid=u_dut.u_array.ctrl_acc_wb_valid;
    assign wb_ready=u_dut.u_array.ctrl_acc_wb_ready;
    assign wb_step=u_dut.u_array.wb_uop_q_r[u_dut.u_array.wb_rd_ptr_r].step_k;
    assign wb_desc=u_dut.u_array.wb_uop_q_r[u_dut.u_array.wb_rd_ptr_r].desc_id;
    assign array_valid=u_dut.out_valid;
    assign array_ready=u_dut.out_ready;
    assign array_desc=u_dut.array_desc_id;
    for (genvar i=0;i<4;++i) begin : g_lane
        for (genvar k=0;k<8;++k) begin : g_operand
            assign uop_a[i][k]=u_dut.a_tile[i][32*k+:32];
            assign uop_b[i][k]=u_dut.b_tile[i][32*k+:32];
        end
        for (genvar j=0;j<4;++j) begin : g_result
            assign tile_data[i][j]=tile_packed[i][j];
        end
    end
endmodule

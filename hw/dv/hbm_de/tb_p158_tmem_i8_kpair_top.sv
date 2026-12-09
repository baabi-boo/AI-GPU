// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module tb_p158_tmem_i8_kpair_top
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;
(
    input wire clk, reset,
    input wire alloc_valid,
    output wire alloc_ready, alloc_rsp_valid,
    output wire [2:0] alloc_rsp_status,
    output wire [TMEM_REGION_ID_W-1:0] alloc_rsp_region,
    output wire [TMEM_COL_W-1:0] alloc_rsp_col, alloc_rsp_buf_b_col,
    output wire [9:0] alloc_rsp_cols,
    input wire st_req_valid,
    output wire st_req_ready,
    input wire [TMEM_TAG_W-1:0] st_req_tag,
    input wire [TMEM_ROW_W-1:0] st_req_row,
    input wire [63:0] st_data [8],
    output wire st_ack_valid,
    input wire st_ack_ready,
    output wire [TMEM_TAG_W-1:0] st_ack_tag,
    output wire [4:0] st_ack_warp_id,
    output wire [2:0] st_ack_status,
    output wire [TMEM_NUM_BANKS-1:0] commit_valid,
    output wire [TMEM_BANK_ADDR_W-1:0] commit_addr [TMEM_NUM_BANKS],
    output wire [63:0] commit_data [TMEM_NUM_BANKS],
    output wire tmem_deadlock, tmem_bounds,

    input wire published, source_protocol_fault,
    input wire [31:0] published_epoch, cmd_epoch,
    input wire cmd_valid,
    output wire cmd_ready,
    input wire [7:0] cmd_desc_id,
    input wire ld_terminal_allow, array_terminal_allow,
    output wire rsp_valid,
    input wire rsp_ready,
    output wire [7:0] rsp_desc_id,
    output wire [31:0] rsp_epoch,
    output wire [1:0] rsp_status,
    output wire [31:0] rsp_d_tile [4][4],
    output wire [4:0] rsp_flags,
    output wire [1:0] rsp_ld_paid, rsp_ld_ecc_ce, rsp_ld_ecc_ue, rsp_uop_paid,
    output wire [5:0] rsp_ld_status,
    output wire rsp_array_paid, busy, parked, protocol_fault,

    output wire ld_valid, ld_ready,
    output wire [7:0] ld_tag,
    output wire [TMEM_ROW_W-1:0] ld_row,
    output wire [TMEM_COL_W-1:0] ld_col,
    output wire ld_rsp_valid, ld_rsp_ready,
    output wire [7:0] ld_rsp_tag,
    output wire [4:0] ld_rsp_warp_id,
    output wire [2:0] ld_rsp_status,
    output wire [63:0] ld_data [8],
    output wire [7:0] ld_rsp_lane_mask,
    output wire ld_rsp_last, ld_rsp_ecc_ce, ld_rsp_ecc_ue,
    output wire uop_valid, uop_ready,
    output wire [7:0] uop_desc, uop_step,
    output wire uop_first, uop_last, uop_exact_mode,
    output wire [31:0] uop_a [4][8],
    output wire [31:0] uop_b [4][8],
    output wire wb_valid, wb_ready,
    output wire [7:0] wb_desc, wb_step,
    output wire out_valid, out_ready,
    output wire [7:0] out_desc_id
);
    tmem_alloc_rsp_t alloc_rsp;
    tmem_status_e st_ack_status_t, ld_rsp_status_t;
    tmem_status_e [1:0] rsp_ld_status_t;
    tcu_v2_fp_flags_t rsp_flags_t, flags_out;
    wire [7:0][63:0] st_data_packed, ld_rsp_data;
    wire [TMEM_NUM_BANKS-1:0][TMEM_BANK_ADDR_W-1:0] full_write_commit_addr;
    wire [TMEM_NUM_BANKS-1:0][63:0] full_write_commit_data;
    wire [3:0][3:0][31:0] rsp_d_tile_t, c_tile_in, d_tile_out;
    wire [3:0][255:0] a_tile_in, b_tile_in;
    wire [3:0][7:0] scale_a_in, scale_b_in;
    wire [3:0][31:0] bias_in;
    tcu_v2_uop_t uop_in;
    assign alloc_rsp_valid=alloc_rsp.valid;
    assign alloc_rsp_status=alloc_rsp.status;
    assign alloc_rsp_region=alloc_rsp.region_id;
    assign alloc_rsp_col=alloc_rsp.col_offset;
    assign alloc_rsp_buf_b_col=alloc_rsp.buf_b_col_offset;
    assign alloc_rsp_cols=alloc_rsp.num_columns;
    assign st_ack_status=st_ack_status_t;
    assign ld_rsp_status=ld_rsp_status_t;
    assign rsp_ld_status=rsp_ld_status_t;
    assign rsp_flags=rsp_flags_t;
    assign uop_desc=uop_in.desc_id;
    assign uop_step=uop_in.step_k;
    assign uop_first=uop_in.is_first_k;
    assign uop_last=uop_in.is_last_k;
    assign uop_exact_mode = uop_in.step_m=='0 && uop_in.step_n=='0
                         && uop_in.fmt_a==TCU_V2_FMT_INT8 && uop_in.fmt_b==TCU_V2_FMT_INT8
                         && uop_in.fmt_d==TCU_V2_FMT_I32 && uop_in.scale_fmt==TCU_V2_SCALE_NONE
                         && uop_in.rm==TCU_V2_RM_RNE && uop_in.act==TCU_V2_ACT_NONE
                         && !uop_in.accum_en && !uop_in.bias_en && !uop_in.sparse_en && !uop_in.int_saturate
                         && (scale_a_in=='0) && (scale_b_in=='0) && (c_tile_in=='0) && (bias_in=='0);

    for(genvar j=0;j<8;++j) begin : g_transport
        assign st_data_packed[j]=st_data[j];
        assign ld_data[j]=ld_rsp_data[j];
    end
    for(genvar j=0;j<TMEM_NUM_BANKS;++j) begin : g_commits
        assign commit_addr[j]=full_write_commit_addr[j];
        assign commit_data[j]=full_write_commit_data[j];
    end
    for(genvar m=0;m<4;++m) begin : g_score_m
        for(genvar n=0;n<4;++n) begin : g_score_n
            assign rsp_d_tile[m][n]=rsp_d_tile_t[m][n];
        end
        for(genvar k=0;k<8;++k) begin : g_score_k
            assign uop_a[m][k]=a_tile_in[m][32*k+:32];
            assign uop_b[m][k]=b_tile_in[m][32*k+:32];
        end
    end

    p158_stock_tmem_fixture u_mem (
        .clk,.reset,.alloc_valid,.alloc_ready,.alloc_rsp,
        .st_req_valid,.st_req_ready,.st_req_tag,.st_req_row_base(st_req_row),.st_req_data(st_data_packed),
        .st_ack_valid,.st_ack_ready,.st_ack_tag,.st_ack_warp_id,.st_ack_status(st_ack_status_t),
        .tmem_ld_valid(ld_valid),.tmem_ld_ready(ld_ready),.ld_tag,.ld_row,.ld_col,
        .ld_rsp_valid,.ld_rsp_ready,.ld_rsp_tag,.ld_rsp_warp_id,.ld_rsp_status(ld_rsp_status_t),.ld_rsp_data,
        .ld_rsp_lane_mask,.ld_rsp_last,.ld_rsp_ecc_ce,.ld_rsp_ecc_ue,
        .full_write_commit_valid(commit_valid),.full_write_commit_addr,.full_write_commit_data,
        .deadlock_fault_out(tmem_deadlock),.bounds_fault_out(tmem_bounds)
    );

    VX_dxa_v2_tmem_i8_kpair_consumer u_consumer (
        .clk,.reset,.published,.source_protocol_fault(source_protocol_fault||tmem_deadlock||tmem_bounds),
        .published_epoch,.cmd_epoch,.cmd_valid,.cmd_ready,.cmd_desc_id,.rsp_valid,.rsp_ready,.rsp_desc_id,
        .rsp_epoch,.rsp_status,.rsp_d_tile(rsp_d_tile_t),.rsp_flags(rsp_flags_t),
        .rsp_ld_paid,.rsp_ld_status(rsp_ld_status_t),.rsp_ld_ecc_ce,.rsp_ld_ecc_ue,
        .rsp_uop_paid,.rsp_array_paid,.busy,.parked,.protocol_fault,.ld_terminal_allow,.array_terminal_allow,
        .ld_valid,.ld_ready,.ld_tag,.ld_row,.ld_col,.ld_rsp_valid,.ld_rsp_ready,.ld_rsp_tag,
        .ld_rsp_status(ld_rsp_status_t),.ld_rsp_data,.ld_rsp_lane_mask,.ld_rsp_last,.ld_rsp_ecc_ce,.ld_rsp_ecc_ue,
        .uop_valid,.uop_ready,.uop_in,.a_tile_in,.b_tile_in,.scale_a_in,.scale_b_in,.c_tile_in,.bias_in,
        .out_valid,.out_ready,.d_tile_out,.out_desc_id,.flags_out
    );

    VX_tcu_v2_systolic_top #(.ARRAY_M(4),.ARRAY_N(4),.ARRAY_K(8)) u_array (
        .clk,.reset,.uop_valid,.uop_ready,.uop_in,.a_tile_in,.b_tile_in,.scale_a_in,.scale_b_in,.c_tile_in,.bias_in,
        .out_valid,.out_ready,.d_tile_out,.out_desc_id,.flags_out,`UNUSED_PIN(busy),`UNUSED_PIN(active_cycles_out)
    );
    assign wb_valid=u_array.ctrl_acc_wb_valid;
    assign wb_ready=u_array.ctrl_acc_wb_ready;
    assign wb_desc=u_array.wb_uop_q_r[u_array.wb_rd_ptr_r].desc_id;
    assign wb_step=u_array.wb_uop_q_r[u_array.wb_rd_ptr_r].step_k;
endmodule

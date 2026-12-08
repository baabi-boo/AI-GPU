// SPDX-License-Identifier: Apache-2.0
// Read-only observation board. All non-observation signals connect directly
// to the mounted profile; no injected inner valids or shortcut responses.
module tb_p2_paired_sector_guarded_rs_storage_top (
    input wire clk,
    input wire reset,

    input  wire [1:0] cmd_valid,
    output wire [1:0] cmd_ready,
    input wire [1:0] cmd_op [2],
    input wire [7:0] cmd_id [2],
    input wire [47:0] cmd_addr [2],
    input wire [2:0] cmd_partition [2],
    input wire [511:0] cmd_data [2],
    input wire [1:0] cmd_repl_way [2],

    output wire [1:0] rsp_valid,
    input  wire [1:0] rsp_ready,
    output wire [3:0] rsp_status [2],
    output wire [7:0] rsp_id [2],
    output wire [47:0] rsp_addr [2],
    output wire [2:0] rsp_partition [2],
    output wire [1:0] rsp_way [2],
    output wire [511:0] rsp_data [2],
    output wire [1:0] rsp_dirty,
    output wire [1:0] rsp_ecc_ce,
    output wire [1:0] rsp_ecc_ue,

    input  wire media_format_valid,
    output wire media_format_ready,
    input  wire [1:0] media_format,
    output wire [1:0] storage_format,
    output wire media_open,
    output wire media_format_fault,
    output wire configuration_ok,
    output wire backing_windows_ok,
    output wire [1:0] slice_busy,
    output wire [1:0] slice_parked,
    output wire [1:0] endpoint_protocol_fault,
    output wire [1:0] owner_protocol_fault,
    output wire [1:0] backing_protocol_fault,

    output wire [3:0] phy_cmd_valid,
    input  wire [3:0] phy_cmd_ready,
    output wire [2:0] phy_cmd_op [4],
    output wire [2:0] phy_cmd_bank [4],
    output wire [14:0] phy_cmd_row [4],
    output wire [5:0] phy_cmd_col [4],
    output wire [7:0] phy_cmd_token [4],
    output wire [575:0] phy_cmd_wcode [4],
    input  wire [3:0] phy_cpl_valid,
    output wire [3:0] phy_cpl_ready,
    input  wire [3:0] phy_cpl_write,
    input  wire [7:0] phy_cpl_token [4],
    input  wire [575:0] phy_cpl_rcode [4],
    input  wire [3:0] phy_cpl_error,
    output wire [3:0] refresh_overdue,
    output wire [3:0] phy_protocol_fault,
    output wire guard_protocol_fault,
    output wire [3:0] lane_guard_protocol_fault,
    output wire [5:0] router_protocol_fault,
    output wire span_protocol_fault,
    output wire [3:0] patrol_protocol_fault,

    output wire [1:0] leaf_cmd_op [2],
    output wire [7:0] leaf_cmd_id [2],
    output wire [47:0] leaf_cmd_addr [2],
    output wire [2:0] leaf_cmd_partition [2],
    output wire [511:0] leaf_cmd_data [2],
    output wire [1:0] leaf_cmd_repl_way [2],
    output wire [3:0] leaf_rsp_status [2],
    output wire [7:0] leaf_rsp_id [2],
    output wire [47:0] leaf_rsp_addr [2],
    output wire [2:0] leaf_rsp_partition [2],
    output wire [1:0] leaf_rsp_way [2],
    output wire [511:0] leaf_rsp_data [2],
    output wire [1:0] leaf_cmd_valid,
    output wire [1:0] leaf_cmd_ready,
    output wire [1:0] leaf_rsp_valid,
    output wire [1:0] leaf_rsp_ready,
    output wire [1:0] leaf_rsp_dirty,
    output wire [1:0] leaf_rsp_ecc_ce,
    output wire [1:0] leaf_rsp_ecc_ue,
    output wire [637:0] p2_req [2],
    output wire [1:0] p2_req_ready,
    output wire [570:0] p2_read_rsp [2],
    output wire [1:0] p2_read_rsp_ready,
    output wire [637:0] backing_req [2],
    output wire [1:0] backing_req_ready,
    output wire [570:0] backing_rsp [2],
    output wire [1:0] backing_rsp_ready,
    output wire [637:0] residency_wb_req [2],
    output wire [1:0] residency_wb_req_ready,
    output wire [1:0] write_receipt_valid,
    output wire [1:0] write_receipt_ready,
    output wire [1:0] owner_busy,
    output wire [1:0] owner_backing_owed,
    output wire [1:0] owner_parked,
    output wire [7:0] write_receipt_id [2],
    output wire [47:0] write_receipt_addr [2],
    output wire [2:0] write_receipt_partition [2],
    output wire [63:0] write_receipt_strobe [2],
    output wire [2:0] write_receipt_status [2],
    output wire [1:0] bank_req_valid [2],
    output wire [1:0] bank_req_write [2],
    output wire [1:0] bank_req_is_scrub [2],
    output wire [1:0] bank_rsp_valid [2],
    output wire [1:0] bank_rsp_was_write [2],
    output wire [1:0] bank_rsp_was_scrub [2],
    output wire [1:0] bank_req_set [2][2],
    output wire [2:0] bank_req_way [2][2],
    output wire [3:0] bank_req_row [2][2],
    output wire [7:0] bank_req_word_en [2][2],
    output wire [575:0] bank_req_wdata_cw [2][2],
    output wire [1:0] bank_rsp_set [2][2],
    output wire [2:0] bank_rsp_way [2][2],
    output wire [575:0] bank_rsp_rdata_cw [2][2],
    output wire [1:0] commit_fire,
    output wire [1:0] victim_paid_mask [2],
    output wire [38:0] meta_tag [2],
    output wire [2:0] meta_partition [2],
    output wire [1:0] meta_valid [2],
    output wire [1:0] meta_dirty [2],
    output wire [1:0] meta_parity [2],
    output wire [575:0] raw_codeword [2][2],
    output wire [1:0] fg_req_valid,
    output wire [1:0] fg_req_ready,
    output wire [1:0] fg_req_write,
    output wire [1:0] fg_rsp_valid,
    output wire [1:0] fg_rsp_ready,
    output wire [1:0] fg_rsp_write,
    output wire [1:0] fg_rsp_corrected,
    output wire [1:0] fg_rsp_error,
    output wire [25:0] fg_req_beat [2],
    output wire [7:0] fg_req_tag [2],
    output wire [511:0] fg_req_data [2],
    output wire [63:0] fg_req_strobe [2],
    output wire [7:0] fg_rsp_tag [2],
    output wire [511:0] fg_rsp_data [2]
);

    wire [1:0][1:0] packed_cmd_op;
    wire [1:0][7:0] packed_cmd_id;
    wire [1:0][47:0] packed_cmd_addr;
    wire [1:0][2:0] packed_cmd_partition;
    wire [1:0][511:0] packed_cmd_data;
    wire [1:0][1:0] packed_cmd_repl_way;
    wire [1:0][3:0] packed_rsp_status;
    wire [1:0][7:0] packed_rsp_id;
    wire [1:0][47:0] packed_rsp_addr;
    wire [1:0][2:0] packed_rsp_partition;
    wire [1:0][1:0] packed_rsp_way;
    wire [1:0][511:0] packed_rsp_data;

    VX_p2_paired_sector_guarded_rs_storage_top u_dut (
        .clk, .reset, .cmd_valid, .cmd_ready,
        .cmd_op(packed_cmd_op), .cmd_id(packed_cmd_id), .cmd_addr(packed_cmd_addr), .cmd_partition(packed_cmd_partition),
        .cmd_data(packed_cmd_data), .cmd_repl_way(packed_cmd_repl_way), .rsp_valid, .rsp_ready,
        .rsp_status(packed_rsp_status), .rsp_id(packed_rsp_id), .rsp_addr(packed_rsp_addr), .rsp_partition(packed_rsp_partition),
        .rsp_way(packed_rsp_way), .rsp_data(packed_rsp_data), .rsp_dirty, .rsp_ecc_ce,
        .rsp_ecc_ue, .media_format_valid, .media_format_ready, .media_format,
        .storage_format, .media_open, .media_format_fault, .configuration_ok,
        .backing_windows_ok, .slice_busy, .slice_parked, .endpoint_protocol_fault,
        .owner_protocol_fault, .backing_protocol_fault, .phy_cmd_valid, .phy_cmd_ready,
        .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready,
        .phy_cpl_write, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault, .lane_guard_protocol_fault,
        .router_protocol_fault, .span_protocol_fault, .patrol_protocol_fault
    );

    for (genvar s = 0; s < 2; ++s) begin : g_observe
        localparam integer OBS_SET = (s == 0) ? 0 : 3;
        localparam integer OBS_BANK = (s == 0) ? 0 : 1;
        localparam integer OBS_ROW = (s == 0) ? 4 : 12;

        assign packed_cmd_op[s] = cmd_op[s];
        assign packed_cmd_id[s] = cmd_id[s];
        assign packed_cmd_addr[s] = cmd_addr[s];
        assign packed_cmd_partition[s] = cmd_partition[s];
        assign packed_cmd_data[s] = cmd_data[s];
        assign packed_cmd_repl_way[s] = cmd_repl_way[s];
        assign rsp_status[s] = packed_rsp_status[s];
        assign rsp_id[s] = packed_rsp_id[s];
        assign rsp_addr[s] = packed_rsp_addr[s];
        assign rsp_partition[s] = packed_rsp_partition[s];
        assign rsp_way[s] = packed_rsp_way[s];
        assign rsp_data[s] = packed_rsp_data[s];

        assign leaf_cmd_op[s] = u_dut.g_slice[s].u_endpoint.u_residency.cmd_op;
        assign leaf_cmd_id[s] = u_dut.g_slice[s].u_endpoint.u_residency.cmd_id;
        assign leaf_cmd_addr[s] = u_dut.g_slice[s].u_endpoint.u_residency.cmd_addr;
        assign leaf_cmd_partition[s] = u_dut.g_slice[s].u_endpoint.u_residency.cmd_partition;
        assign leaf_cmd_data[s] = u_dut.g_slice[s].u_endpoint.u_residency.cmd_data;
        assign leaf_cmd_repl_way[s] = u_dut.g_slice[s].u_endpoint.u_residency.cmd_repl_way;
        assign leaf_rsp_status[s] = u_dut.g_slice[s].u_endpoint.u_residency.rsp_status;
        assign leaf_rsp_id[s] = u_dut.g_slice[s].u_endpoint.u_residency.rsp_id;
        assign leaf_rsp_addr[s] = u_dut.g_slice[s].u_endpoint.u_residency.rsp_addr;
        assign leaf_rsp_partition[s] = u_dut.g_slice[s].u_endpoint.u_residency.rsp_partition;
        assign leaf_rsp_way[s] = u_dut.g_slice[s].u_endpoint.u_residency.rsp_way;
        assign leaf_rsp_data[s] = u_dut.g_slice[s].u_endpoint.u_residency.rsp_data;
        assign leaf_cmd_valid[s] = u_dut.g_slice[s].u_endpoint.u_residency.cmd_valid;
        assign leaf_cmd_ready[s] = u_dut.g_slice[s].u_endpoint.u_residency.cmd_ready;
        assign leaf_rsp_valid[s] = u_dut.g_slice[s].u_endpoint.u_residency.rsp_valid;
        assign leaf_rsp_ready[s] = u_dut.g_slice[s].u_endpoint.u_residency.rsp_ready;
        assign leaf_rsp_dirty[s] = u_dut.g_slice[s].u_endpoint.u_residency.rsp_dirty;
        assign leaf_rsp_ecc_ce[s] = u_dut.g_slice[s].u_endpoint.u_residency.rsp_ecc_ce;
        assign leaf_rsp_ecc_ue[s] = u_dut.g_slice[s].u_endpoint.u_residency.rsp_ecc_ue;
        assign p2_req[s] = u_dut.p2_req[s];
        assign p2_req_ready[s] = u_dut.p2_req_ready[s];
        assign p2_read_rsp[s] = u_dut.p2_read_rsp[s];
        assign p2_read_rsp_ready[s] = u_dut.p2_read_rsp_ready[s];
        assign backing_req[s] = u_dut.backing_req[s];
        assign backing_req_ready[s] = u_dut.backing_req_ready[s];
        assign backing_rsp[s] = u_dut.backing_rsp[s];
        assign backing_rsp_ready[s] = u_dut.backing_rsp_ready[s];
        assign residency_wb_req[s] = u_dut.g_slice[s].u_endpoint.u_residency.wb_req_out;
        assign residency_wb_req_ready[s] = u_dut.g_slice[s].u_endpoint.u_residency.wb_req_ready;
        assign write_receipt_valid[s] = u_dut.write_receipt_valid[s];
        assign write_receipt_ready[s] = u_dut.write_receipt_ready[s];
        assign owner_busy[s] = u_dut.owner_busy[s];
        assign owner_backing_owed[s] = u_dut.owner_backing_owed[s];
        assign owner_parked[s] = u_dut.owner_parked[s];
        assign write_receipt_id[s] = u_dut.write_receipt_id[s];
        assign write_receipt_addr[s] = u_dut.write_receipt_addr[s];
        assign write_receipt_partition[s] = u_dut.write_receipt_partition[s];
        assign write_receipt_strobe[s] = u_dut.write_receipt_strobe[s];
        assign write_receipt_status[s] = u_dut.write_receipt_status[s];
        assign bank_req_valid[s] = u_dut.g_slice[s].u_endpoint.u_residency.u_data_bank.bank_req_valid;
        assign bank_req_write[s] = u_dut.g_slice[s].u_endpoint.u_residency.u_data_bank.bank_req_write;
        assign bank_req_is_scrub[s] = u_dut.g_slice[s].u_endpoint.u_residency.u_data_bank.bank_req_is_scrub;
        assign bank_rsp_valid[s] = u_dut.g_slice[s].u_endpoint.u_residency.u_data_bank.bank_rsp_valid;
        assign bank_rsp_was_write[s] = u_dut.g_slice[s].u_endpoint.u_residency.u_data_bank.bank_rsp_was_write;
        assign bank_rsp_was_scrub[s] = u_dut.g_slice[s].u_endpoint.u_residency.u_data_bank.bank_rsp_was_scrub;
        assign commit_fire[s] = u_dut.g_slice[s].u_endpoint.u_residency.commit_fire;
        assign victim_paid_mask[s] = u_dut.g_slice[s].u_endpoint.u_residency.victim_paid_mask_q;
        assign meta_tag[s] = u_dut.g_slice[s].u_endpoint.u_residency.meta_q[OBS_SET][2].tag;
        assign meta_partition[s] = u_dut.g_slice[s].u_endpoint.u_residency.meta_q[OBS_SET][2].partition;
        assign meta_valid[s] = u_dut.g_slice[s].u_endpoint.u_residency.meta_q[OBS_SET][2].valid_mask;
        assign meta_dirty[s] = u_dut.g_slice[s].u_endpoint.u_residency.meta_q[OBS_SET][2].dirty_mask;
        assign meta_parity[s] = u_dut.g_slice[s].u_endpoint.u_residency.meta_q[OBS_SET][2].parity;
        assign fg_req_valid[s] = u_dut.u_backing.fg_req_valid[s];
        assign fg_req_ready[s] = u_dut.u_backing.fg_req_ready[s];
        assign fg_req_write[s] = u_dut.u_backing.fg_req_write[s];
        assign fg_rsp_valid[s] = u_dut.u_backing.fg_rsp_valid[s];
        assign fg_rsp_ready[s] = u_dut.u_backing.fg_rsp_ready[s];
        assign fg_rsp_write[s] = u_dut.u_backing.fg_rsp_write[s];
        assign fg_rsp_corrected[s] = u_dut.u_backing.fg_rsp_corrected[s];
        assign fg_rsp_error[s] = u_dut.u_backing.fg_rsp_error[s];
        assign fg_req_beat[s] = u_dut.u_backing.fg_req_beat[s];
        assign fg_req_tag[s] = u_dut.u_backing.fg_req_tag[s];
        assign fg_req_data[s] = u_dut.u_backing.fg_req_data[s];
        assign fg_req_strobe[s] = u_dut.u_backing.fg_req_strobe[s];
        assign fg_rsp_tag[s] = u_dut.u_backing.fg_rsp_tag[s];
        assign fg_rsp_data[s] = u_dut.u_backing.fg_rsp_data[s];

        for (genvar bank = 0; bank < 2; ++bank) begin : g_bank
            assign bank_req_set[s][bank] = u_dut.g_slice[s].u_endpoint.u_residency.u_data_bank.bank_req_set[bank];
            assign bank_req_way[s][bank] = u_dut.g_slice[s].u_endpoint.u_residency.u_data_bank.bank_req_way[bank];
            assign bank_req_row[s][bank] = u_dut.g_slice[s].u_endpoint.u_residency.u_data_bank.g_banks[bank].bank_addr;
            assign bank_req_word_en[s][bank] = u_dut.g_slice[s].u_endpoint.u_residency.u_data_bank.bank_req_word_en[bank];
            assign bank_req_wdata_cw[s][bank] = u_dut.g_slice[s].u_endpoint.u_residency.u_data_bank.bank_req_wdata_cw[bank];
            assign bank_rsp_set[s][bank] = u_dut.g_slice[s].u_endpoint.u_residency.u_data_bank.bank_rsp_set[bank];
            assign bank_rsp_way[s][bank] = u_dut.g_slice[s].u_endpoint.u_residency.u_data_bank.bank_rsp_way[bank];
            assign bank_rsp_rdata_cw[s][bank] = u_dut.g_slice[s].u_endpoint.u_residency.u_data_bank.bank_rsp_rdata_cw[bank];
        end
        for (genvar sec = 0; sec < 2; ++sec) begin : g_snapshot
            assign raw_codeword[s][sec] = u_dut.g_slice[s].u_endpoint.u_residency.u_data_bank
                .g_banks[OBS_BANK].u_bank_sram.ram[OBS_ROW + sec];
        end
    end
endmodule

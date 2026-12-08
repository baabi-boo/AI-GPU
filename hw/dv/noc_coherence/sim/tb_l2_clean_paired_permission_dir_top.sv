// SPDX-License-Identifier: Apache-2.0
// A single physical directory way over eight real stock RAM rows.
// All extra ports are passive observations of the actual storage/ECC path.
module tb_l2_clean_paired_permission_dir_top (
    input wire clk,
    input wire reset,
    output wire configuration_ok,
    output wire init_done,
    output wire busy,
    output wire parked,

    input wire cmd_valid,
    output wire cmd_ready,
    input wire [1:0] cmd_op,
    input wire [7:0] cmd_id,
    input wire [47:0] cmd_addr,
    input wire [2:0] cmd_partition,
    input wire [4:0] cmd_requester,
    input wire [1:0] cmd_sector_mask,

    output wire rsp_valid,
    input wire rsp_ready,
    output wire [1:0] rsp_op,
    output wire [7:0] rsp_id,
    output wire [47:0] rsp_addr,
    output wire [2:0] rsp_partition,
    output wire [4:0] rsp_requester,
    output wire [1:0] rsp_sector_mask,
    output wire [3:0] rsp_status,
    output wire rsp_way_valid,
    output wire rsp_way,
    output wire [63:0] rsp_before_row,
    output wire [63:0] rsp_after_row,
    output wire rsp_commit_verified,
    output wire rsp_fault_valid,
    output wire rsp_fault_way,
    output wire rsp_ecc_ce,
    output wire rsp_ecc_ue,
    output wire [7:0] rsp_ecc_syndrome,

    output wire actual_init,
    output wire actual_lookup_read,
    output wire actual_verify_read,
    output wire actual_verify_exact,
    output wire actual_ram_read,
    output wire actual_ram_write,
    output wire [2:0] actual_ram_raddr,
    output wire [2:0] actual_ram_waddr,
    output wire [71:0] actual_ram_wcode,
    output wire [71:0] actual_ram_rcode,
    output wire [71:0] actual_ram_rows [8],

    output wire actual_decoder_input_valid,
    output wire [71:0] actual_decoder_input_code,
    output wire actual_decoder_output_valid,
    output wire [63:0] actual_decoder_output_row,
    output wire actual_decoder_ce,
    output wire actual_decoder_ue,
    output wire [7:0] actual_decoder_syndrome,
    output wire actual_decoder_row_canonical,

    output wire actual_encoder_input_valid,
    output wire [63:0] actual_encoder_input_row,
    output wire actual_encoder_output_valid,
    output wire [71:0] actual_encoder_output_code
);
    VX_l2_clean_paired_permission_dir #(
        .NUM_SETS(8), .NUM_WAYS(1),
        .WINDOW_BASE(48'h0000_0000_2000), .WINDOW_END(48'h0000_0000_3000)
    ) u_dut (
        .clk, .reset, .configuration_ok, .init_done, .busy, .parked,
        .cmd_valid, .cmd_ready, .cmd_op, .cmd_id, .cmd_addr, .cmd_partition,
        .cmd_requester, .cmd_sector_mask,
        .rsp_valid, .rsp_ready, .rsp_op, .rsp_id, .rsp_addr, .rsp_partition,
        .rsp_requester, .rsp_sector_mask, .rsp_status, .rsp_way_valid, .rsp_way,
        .rsp_before_row, .rsp_after_row, .rsp_commit_verified, .rsp_fault_valid,
        .rsp_fault_way, .rsp_ecc_ce, .rsp_ecc_ue, .rsp_ecc_syndrome
    );

    assign actual_init = u_dut.init_scrub;
    assign actual_lookup_read = u_dut.lookup_read;
    assign actual_verify_read = u_dut.verify_read;
    assign actual_verify_exact = u_dut.verify_exact;
    assign actual_ram_read = u_dut.g_way[0].u_dir_way_ram.read;
    assign actual_ram_write = u_dut.g_way[0].u_dir_way_ram.write
                           && u_dut.g_way[0].u_dir_way_ram.wren;
    assign actual_ram_raddr = u_dut.g_way[0].u_dir_way_ram.raddr;
    assign actual_ram_waddr = u_dut.g_way[0].u_dir_way_ram.waddr;
    assign actual_ram_wcode = u_dut.g_way[0].u_dir_way_ram.wdata;
    assign actual_ram_rcode = u_dut.g_way[0].u_dir_way_ram.rdata;
    for (genvar row = 0; row < 8; ++row) begin : g_observe
        assign actual_ram_rows[row] = u_dut.g_way[0].u_dir_way_ram.ram[row];
    end

    assign actual_decoder_input_valid = u_dut.g_way[0].u_way_decoder.valid_in;
    assign actual_decoder_input_code = u_dut.g_way[0].u_way_decoder.codeword_in;
    assign actual_decoder_output_valid = u_dut.g_way[0].u_way_decoder.valid_out;
    assign actual_decoder_output_row = u_dut.g_way[0].u_way_decoder.data_out;
    assign actual_decoder_ce = u_dut.g_way[0].u_way_decoder.ce_vec_out;
    assign actual_decoder_ue = u_dut.g_way[0].u_way_decoder.ue_vec_out;
    assign actual_decoder_syndrome = u_dut.g_way[0].u_way_decoder.first_syndrome_out;
    assign actual_decoder_row_canonical = u_dut.way_canonical[0];

    assign actual_encoder_input_valid = u_dut.u_write_encoder.valid_in;
    assign actual_encoder_input_row = u_dut.u_write_encoder.data_in;
    assign actual_encoder_output_valid = u_dut.u_write_encoder.valid_out;
    assign actual_encoder_output_code = u_dut.u_write_encoder.codeword_out;
endmodule

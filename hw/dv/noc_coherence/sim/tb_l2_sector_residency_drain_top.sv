// SPDX-License-Identifier: Apache-2.0
//
// Verification-only board for the fixed, opt-in 4-set/4-way/2-bank
// sector-residency leaf. The storage child and its codeword SRAM are
// untouched. Public writeback is the original packed P2 request. The
// remaining outputs are read-only observations; none drives the DUT.

module tb_l2_sector_residency_drain_top (
    input  wire         clk,
    input  wire         reset,
    output wire         configuration_ok,
    output wire         busy,
    output wire         parked,
    output wire         protocol_fault,

    input  wire         cmd_valid,
    output wire         cmd_ready,
    input  wire [1:0]   cmd_op,
    input  wire [7:0]   cmd_id,
    input  wire [47:0]  cmd_addr,
    input  wire [2:0]   cmd_partition,
    input  wire [511:0] cmd_data,
    input  wire [1:0]   cmd_repl_way,
    output wire [3:0]   cmd_ways_live,

    output wire         rsp_valid,
    input  wire         rsp_ready,
    output wire [3:0]   rsp_status,
    output wire [7:0]   rsp_id,
    output wire [47:0]  rsp_addr,
    output wire [2:0]   rsp_partition,
    output wire [1:0]   rsp_way,
    output wire [511:0] rsp_data,
    output wire         rsp_dirty,
    output wire         rsp_ecc_ce,
    output wire         rsp_ecc_ue,

    output wire [637:0] wb_req_out,
    input  wire         wb_req_ready,
    input  wire         write_receipt_valid,
    output wire         write_receipt_ready,
    input  wire [7:0]   write_receipt_id,
    input  wire [47:0]  write_receipt_addr,
    input  wire [2:0]   write_receipt_partition,
    input  wire [63:0]  write_receipt_strobe,
    input  wire [2:0]   write_receipt_status,

    output wire [1:0]   bank_req_valid,
    output wire [1:0]   bank_req_write,
    output wire [1:0]   bank_req_is_scrub,
    output wire [1:0]   bank_req_set [2],
    output wire [2:0]   bank_req_way [2],
    output wire [7:0]   bank_req_word_en [2],
    output wire [3:0]   bank_req_row [2],
    output wire [575:0] bank_req_wdata_cw [2],

    output wire [1:0]   bank_rsp_valid,
    output wire [1:0]   bank_rsp_was_write,
    output wire [1:0]   bank_rsp_was_scrub,
    output wire [1:0]   bank_rsp_set [2],
    output wire [2:0]   bank_rsp_way [2],
    output wire [575:0] bank_rsp_rdata_cw [2],

    output wire         resident_cleanup_fire,
    output wire         resident_drain_pinned,
    output wire         commit_fire,
    output wire [1:0]   victim_paid_mask,
    output wire [38:0]  meta_a_tag,
    output wire [2:0]   meta_a_partition,
    output wire [1:0]   meta_a_valid,
    output wire [1:0]   meta_a_dirty,
    output wire [1:0]   meta_a_parity,
    output wire [3:0]   meta_site_live,
    output wire [575:0] raw_codeword [5]
);

    wire VX_p2_coh_bridge_pkg::p2_backing_mem_req_t wb_request;
    assign wb_req_out = wb_request;

    VX_l2_sector_residency_drain u_dut (
        .clk                     (clk),
        .reset                   (reset),
        .configuration_ok        (configuration_ok),
        .busy                    (busy),
        .parked                  (parked),
        .protocol_fault          (protocol_fault),
        .cmd_valid               (cmd_valid),
        .cmd_ready               (cmd_ready),
        .cmd_op                  (cmd_op),
        .cmd_id                  (cmd_id),
        .cmd_addr                (cmd_addr),
        .cmd_partition           (cmd_partition),
        .cmd_data                (cmd_data),
        .cmd_repl_way            (cmd_repl_way),
        .cmd_ways_live           (cmd_ways_live),
        .rsp_valid               (rsp_valid),
        .rsp_ready               (rsp_ready),
        .rsp_status              (rsp_status),
        .rsp_id                  (rsp_id),
        .rsp_addr                (rsp_addr),
        .rsp_partition           (rsp_partition),
        .rsp_way                 (rsp_way),
        .rsp_data                (rsp_data),
        .rsp_dirty               (rsp_dirty),
        .rsp_ecc_ce              (rsp_ecc_ce),
        .rsp_ecc_ue              (rsp_ecc_ue),
        .wb_req_out              (wb_request),
        .wb_req_ready            (wb_req_ready),
        .write_receipt_valid     (write_receipt_valid),
        .write_receipt_ready     (write_receipt_ready),
        .write_receipt_id        (write_receipt_id),
        .write_receipt_addr      (write_receipt_addr),
        .write_receipt_partition (write_receipt_partition),
        .write_receipt_strobe    (write_receipt_strobe),
        .write_receipt_status    (write_receipt_status)
    );

    // Actual granted request inputs and registered outputs at the bank
    // instance. The request has no READY; VALID is the bank's enable.
    assign bank_req_valid = u_dut.u_data_bank.bank_req_valid;
    assign bank_req_write = u_dut.u_data_bank.bank_req_write;
    assign bank_req_is_scrub = u_dut.u_data_bank.bank_req_is_scrub;
    assign bank_rsp_valid = u_dut.u_data_bank.bank_rsp_valid;
    assign bank_rsp_was_write = u_dut.u_data_bank.bank_rsp_was_write;
    assign bank_rsp_was_scrub = u_dut.u_data_bank.bank_rsp_was_scrub;

    for (genvar bank = 0; bank < 2; ++bank) begin : g_passive_bank
        assign bank_req_set[bank] = u_dut.u_data_bank.bank_req_set[bank];
        assign bank_req_way[bank] = u_dut.u_data_bank.bank_req_way[bank];
        assign bank_req_word_en[bank] = u_dut.u_data_bank.bank_req_word_en[bank];
        assign bank_req_row[bank] = u_dut.u_data_bank.g_banks[bank].bank_addr;
        assign bank_req_wdata_cw[bank] = u_dut.u_data_bank.bank_req_wdata_cw[bank];
        assign bank_rsp_set[bank] = u_dut.u_data_bank.bank_rsp_set[bank];
        assign bank_rsp_way[bank] = u_dut.u_data_bank.bank_rsp_way[bank];
        assign bank_rsp_rdata_cw[bank] = u_dut.u_data_bank.bank_rsp_rdata_cw[bank];
    end

    assign resident_cleanup_fire = u_dut.resident_cleanup_fire;
    assign resident_drain_pinned = u_dut.resident_drain_q && u_dut.victim_pinned_q;
    assign commit_fire = u_dut.commit_fire;
    assign victim_paid_mask = u_dut.victim_paid_mask_q;

    assign meta_a_tag = u_dut.meta_q[0][2].tag;
    assign meta_a_partition = u_dut.meta_q[0][2].partition;
    assign meta_a_valid = u_dut.meta_q[0][2].valid_mask;
    assign meta_a_dirty = u_dut.meta_q[0][2].dirty_mask;
    assign meta_a_parity = u_dut.meta_q[0][2].parity;
    assign meta_site_live[0] = |u_dut.meta_q[0][2].valid_mask;
    assign meta_site_live[1] = |u_dut.meta_q[2][2].valid_mask;
    assign meta_site_live[2] = |u_dut.meta_q[1][2].valid_mask;
    assign meta_site_live[3] = |u_dut.meta_q[0][1].valid_mask;

    // The stock non-SYNTHESIS SRAM declaration is at u_bank_sram.ram.
    // Fixed sites: A lower/upper, another set in bank 0, a set in bank 1,
    // and the alternate way of A's set. No dynamic scan or storage copy.
    assign raw_codeword[0] = u_dut.u_data_bank.g_banks[0].u_bank_sram.ram[4];
    assign raw_codeword[1] = u_dut.u_data_bank.g_banks[0].u_bank_sram.ram[5];
    assign raw_codeword[2] = u_dut.u_data_bank.g_banks[0].u_bank_sram.ram[13];
    assign raw_codeword[3] = u_dut.u_data_bank.g_banks[1].u_bank_sram.ram[5];
    assign raw_codeword[4] = u_dut.u_data_bank.g_banks[0].u_bank_sram.ram[2];

endmodule

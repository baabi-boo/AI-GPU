// SPDX-License-Identifier: Apache-2.0

// Optional clean demand-read repair qualification for an eight-word sector.
// The caller supplies the owned demand event and retains the selected SRAM
// address, corrected codeword and repair mask through the real bank ACK.
module VX_l2_clean_demand_repair_admit (
    input  wire       demand_read_qualified,
    input  wire       dec_valid,
    input  wire       dec_ce,
    input  wire       dec_ue,
    input  wire [7:0] dec_ce_word_mask,
    input  wire       selected_dirty,
    output wire       repair_admit,
    output wire [7:0] repair_word_mask
);
    wire ce_mask_parity = ^dec_ce_word_mask;
    wire ce_mask_known = (ce_mask_parity === 1'b0) || (ce_mask_parity === 1'b1);

    // Unknown bits must not select words, even if some other bit proves
    // the mask is nonzero. No victim decode, dirty hit or UE is admitted.
    assign repair_admit = (demand_read_qualified === 1'b1) && (dec_valid === 1'b1)
        && (dec_ce === 1'b1) && (dec_ue === 1'b0) && (selected_dirty === 1'b0)
        && ce_mask_known && ((|dec_ce_word_mask) === 1'b1);
    assign repair_word_mask = repair_admit ? dec_ce_word_mask : 8'd0;
endmodule

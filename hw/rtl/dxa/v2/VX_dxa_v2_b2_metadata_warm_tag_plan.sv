// SPDX-License-Identifier: Apache-2.0

// Finite transport tag plan for the exclusive protected metadata page.
// The cold seed keeps AD/AE/B0..B3 in its original owner. A warm ordinal
// starts at one; it is the prior paid generation count, not an epoch slice.
module VX_dxa_v2_b2_metadata_warm_tag_plan (
    input  wire [7:0] warm_ordinal,
    output wire plan_valid,
    output wire [7:0] revoke_cfg_tag,
    output wire [7:0] install_cfg_tag,
    output wire [7:0] write_tag_base
);
    // At the largest possible eight-bit input, B0 + (255 << 4) + 3
    // is 4259. Preserve all carry bits before deciding if any tag fits.
    wire [12:0] ordinal = {5'd0, warm_ordinal};
    wire [12:0] cfg_offset = ordinal << 1;
    wire [12:0] revoke_wide = (warm_ordinal === 8'd1) ? 13'h0af : 13'h0b1 + cfg_offset;
    wire [12:0] install_wide = 13'h0b2 + cfg_offset;
    wire [12:0] write_wide = 13'h0b0 + (ordinal << 4);
    wire [12:0] write_last = write_wide + 13'd3;
    wire ordinal_known = ((^warm_ordinal) === 1'b0) || ((^warm_ordinal) === 1'b1);

    assign plan_valid = ordinal_known && (warm_ordinal != 8'd0)
        && (revoke_wide <= 13'h0ff) && (install_wide <= 13'h0ff)
        && (write_last <= 13'h0ff);

    // The four actual write tags are write_tag_base | index[1:0].
    // Reject the whole plan, rather than returning plausible partial tags.
    assign revoke_cfg_tag = plan_valid ? revoke_wide[7:0] : '0;
    assign install_cfg_tag = plan_valid ? install_wide[7:0] : '0;
    assign write_tag_base = plan_valid ? write_wide[7:0] : '0;
endmodule

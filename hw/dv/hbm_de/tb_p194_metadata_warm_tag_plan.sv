// SPDX-License-Identifier: Apache-2.0

// Exhaustive digital policy unit. It deliberately does not model a seed,
// actual read/write ownership, media, or a descriptor queue.
module tb_p194_metadata_warm_tag_plan;
    logic [7:0] warm_ordinal;
    wire plan_valid;
    wire [7:0] revoke_cfg_tag, install_cfg_tag, write_tag_base;

    VX_dxa_v2_b2_metadata_warm_tag_plan dut (.*);

    bit [255:0] occupied;
    int unsigned checks, known_vectors, unknown_vectors;

    function automatic logic [23:0] expected(input logic [7:0] k);
        // Literal published / next bounded transport layout, independent
        // of the implementation's widened arithmetic.
        case (k)
            8'd1: return 24'haf_b4_c0;
            8'd2: return 24'hb5_b6_d0;
            8'd3: return 24'hb7_b8_e0;
            8'd4: return 24'hb9_ba_f0;
            default: return '0;
        endcase
    endfunction

    task automatic check(input bit predicate, input string label);
        checks++;
        if (!predicate) $fatal(1, "ordinal %b: %s", warm_ordinal, label);
    endtask

    task automatic claim(input logic [7:0] tag);
        check(occupied[tag] === 1'b0, "configuration/write role aliases a reserved transport tag");
        occupied[tag] = 1'b1;
    endtask

    task automatic refused();
        check((plan_valid === 1'b0) && ({revoke_cfg_tag, install_cfg_tag, write_tag_base} === 24'd0),
            "invalid ordinal returned a partial, aliased, or unknown plan");
    endtask

`ifdef P194_TRUE_FOUR_STATE
    task automatic unknown_ordinal(input logic [7:0] ordinal);
        warm_ordinal = ordinal;
        #1;
        unknown_vectors++;
        refused();
    endtask
`endif

    initial begin
        known_vectors = 0;
        unknown_vectors = 0;
        checks = 0;
        occupied = '0;
        // The inherited cold profile retains these six reservations.
        occupied[8'had] = 1'b1;
        occupied[8'hae] = 1'b1;
        occupied[8'hb0] = 1'b1;
        occupied[8'hb1] = 1'b1;
        occupied[8'hb2] = 1'b1;
        occupied[8'hb3] = 1'b1;

        for (int unsigned k = 0; k < 256; k++) begin
            warm_ordinal = 8'(k);
            #1;
            known_vectors++;
            if ((k >= 1) && (k <= 4)) begin
                check(plan_valid === 1'b1, "supported ordinal was refused");
                check({revoke_cfg_tag, install_cfg_tag, write_tag_base} === expected(8'(k)),
                    "canonical retained/requested tags changed");
                check(write_tag_base[1:0] === 2'b00, "write tags do not fit an aligned four-tag interval");
                claim(revoke_cfg_tag);
                claim(install_cfg_tag);
                for (int unsigned beat = 0; beat < 4; beat++)
                    claim(write_tag_base | 8'(beat));
            end else refused();
        end
        check(known_vectors == 256, "did not sweep every possible eight-bit ordinal");

`ifdef P194_TRUE_FOUR_STATE
        // Only enable these on a four-state simulator. Verilator's regular
        // two-state mode is not evidence about preservation of X or Z.
        unknown_ordinal(8'bx000_0001);
        unknown_ordinal(8'b0000_0z10);
        unknown_ordinal(8'b0000_00x1);
        unknown_ordinal(8'bxxxx_xxxx);
        unknown_ordinal(8'bzzzz_zzzz);
        warm_ordinal = 8'd3;
        #1;
        check(plan_valid && {revoke_cfg_tag, install_cfg_tag, write_tag_base} === 24'hb7_b8_e0,
            "a prior unknown value persisted after a known coherent ordinal");
`endif

        $display("P194_METADATA_WARM_TAG_PLAN_PASS checks=%0d known=%0d unknown=%0d",
            checks, known_vectors, unknown_vectors);
        $finish;
    end
endmodule

// SPDX-License-Identifier: Apache-2.0

module tb_p198_scoped_post_rearm_check;
    localparam logic [16:0] SAFE_CONTROLS = 17'b00_111_111_1111_111_00;
    logic [16:0] controls;
    logic [15:0] ledger_marks;
    logic [255:0] frontiers;
    wire reset, independent_fault, physical_route, writer_quiet, old_paths_quiet;
    wire granted_valid, previous_valid, seal_valid;
    wire activate_report_valid, activate_report_activated, activate_report_revoke_paid, activate_report_install_paid;
    wire current_live, reader_open, current_identity, dispatch_owed, queue_busy;
    logic [31:0] granted_epoch, previous_epoch, seal_epoch;
    logic [31:0] activate_report_from_epoch, activate_report_to_epoch, current_epoch;
    logic [63:0] granted_base, granted_first, granted_last, previous_base, previous_last, seal_end;
    logic [63:0] current_base, current_first, current_last;
    logic [3:0] activate_report_status, activate_report_mask;
    wire [1:0] current_ingress_seen, current_stage_seen, current_ingest_paid,
               current_dispatched, current_host_paid, current_retire_seen;
    wire [1:0][1:0] current_metadata_paid;
    wire [63:0] stock_tail, staged_tail, qualified_tail, retired_tail;
    logic [1:0] slot_live;
    wire rearm_eligible;
    int unsigned checks = 0, unknown_cases = 0;

    assign {reset,independent_fault,physical_route,writer_quiet,old_paths_quiet,
            granted_valid,previous_valid,seal_valid,
            activate_report_valid,activate_report_activated,activate_report_revoke_paid,activate_report_install_paid,
            current_live,reader_open,current_identity,dispatch_owed,queue_busy} = controls;
    assign {current_ingress_seen,current_stage_seen,current_ingest_paid,current_dispatched,
            current_host_paid,current_retire_seen,current_metadata_paid} = ledger_marks;
    assign {stock_tail,staged_tail,qualified_tail,retired_tail} = frontiers;

    VX_dxa_v2_b2_scoped_post_rearm_check dut (
        .reset,.independent_fault,.physical_route,.writer_quiet,.old_paths_quiet,
        .granted_valid,.granted_epoch,.granted_base,.granted_first,.granted_last,
        .previous_valid,.previous_epoch,.previous_base,.previous_last,.seal_valid,.seal_epoch,.seal_end,
        .activate_report_valid,.activate_report_activated,.activate_report_from_epoch,.activate_report_to_epoch,
        .activate_report_status,.activate_report_mask,.activate_report_revoke_paid,.activate_report_install_paid,
        .current_live,.reader_open,.current_identity,.current_epoch,.current_base,.current_first,.current_last,
        .current_ingress_seen,.current_stage_seen,.current_ingest_paid,.current_dispatched,.current_host_paid,
        .current_retire_seen,.current_metadata_paid,.stock_tail,.staged_tail,.qualified_tail,.retired_tail,
        .slot_live,.dispatch_owed,.queue_busy,.rearm_eligible
    );

    task automatic setup(
        input logic [31:0] old_epoch, new_epoch,
        input logic [63:0] prior_b, prior_f, prior_l, new_b, new_f, new_l
    );
        controls = SAFE_CONTROLS;
        ledger_marks = '0;
        slot_live = '0;
        frontiers = {4{new_b}};
        {granted_epoch,previous_epoch,seal_epoch,activate_report_from_epoch} = {4{old_epoch}};
        {current_epoch,activate_report_to_epoch} = {2{new_epoch}};
        activate_report_status = 4'd0;
        activate_report_mask = 4'hf;
        {granted_base,granted_first,granted_last} = {prior_b,prior_f,prior_l};
        {previous_base,previous_last,seal_end} = {prior_b,prior_l,prior_l};
        {current_base,current_first,current_last} = {new_b,new_f,new_l};
    endtask

    task automatic check_candidate(input logic want, input string label);
        #1;
        ++checks;
        if (rearm_eligible !== want)
            $fatal(1,"%s: candidate=%b expected=%b old=%h:%h new=%h:%h",
                label,rearm_eligible,want,granted_epoch,granted_last,current_epoch,current_last);
    endtask

`ifdef P198_TRUE_FOUR_STATE
    task automatic refuse_unknown(input string label);
        check_candidate(1'b0,label);
        ++unknown_cases;
    endtask
`endif

    initial begin
        setup(32'd41,32'd77,64'd384,64'd448,64'd512,64'd512,64'd576,64'd640);
        check_candidate(1'b1,"complete independent same-route successor evidence");

        for (int i = 0; i < 17; ++i) begin
            controls = SAFE_CONTROLS ^ (17'd1 << i);
            check_candidate(1'b0,$sformatf("independent raw/control veto bit %0d",i));
        end
        controls = SAFE_CONTROLS;
        for (int i = 0; i < 16; ++i) begin
            ledger_marks = 16'd1 << i;
            check_candidate(1'b0,$sformatf("new ledger owns work in bit %0d",i));
        end
        ledger_marks = '0;
        for (int i = 0; i < 4; ++i) begin
            frontiers = {4{64'd512}} ^ (256'd1 << (64*i+32));
            check_candidate(1'b0,$sformatf("live stock queue frontier %0d contains high-word alias",i));
        end
        frontiers = {4{64'd512}};
        for (int i = 1; i < 4; ++i) begin
            slot_live = 2'(i);
            check_candidate(1'b0,$sformatf("real live slot bitmap %0d",i));
        end
        slot_live = '0;
        for (int i = 1; i < 16; ++i) begin
            activate_report_status = 4'(i);
            check_candidate(1'b0,$sformatf("paid non-OK activation status %0d",i));
        end
        activate_report_status = 4'd0;
        for (int i = 0; i < 15; ++i) begin
            activate_report_mask = 4'(i);
            check_candidate(1'b0,$sformatf("incomplete paid write mask %0d",i));
        end
        activate_report_mask = 4'hf;

        seal_end = 64'h0000_0001_0000_0200;
        check_candidate(1'b0,"older seal full end alias");
        seal_end = 64'd512;
        seal_epoch = 32'd40;
        check_candidate(1'b0,"older epoch cannot lend seal at same end");
        seal_epoch = 32'd41;
        previous_epoch = 32'h8000_0029;
        check_candidate(1'b0,"previous full epoch differs from paid grant");
        previous_epoch = 32'd41;
        previous_base = 64'd256;
        check_candidate(1'b0,"previous base differs independently of expected end");
        previous_base = 64'd384;
        previous_last = 64'd640;
        check_candidate(1'b0,"previous last differs independently of expected base");
        previous_last = 64'd512;
        activate_report_from_epoch = 32'd40;
        check_candidate(1'b0,"paid report is for an older origin");
        activate_report_from_epoch = 32'd41;
        activate_report_to_epoch = 32'h8000_004d;
        check_candidate(1'b0,"paid report successor epoch alias");
        activate_report_to_epoch = 32'd77;
        granted_first = 64'h0000_0001_0000_01c0;
        check_candidate(1'b0,"old grant first ticket is not real");
        granted_first = 64'd448;
        current_first = 64'd608;
        check_candidate(1'b0,"new checked first ticket not exact");
        current_first = 64'd576;
        current_last = 64'h0000_0001_0000_0280;
        check_candidate(1'b0,"new checked last ticket high-word alias");

        setup(32'd41,32'd77,64'd384,64'd448,64'd512,64'd640,64'd704,64'd768);
        check_candidate(1'b0,"well-shaped new pair with a gap from prior paid end");
        setup(32'd41,32'd77,64'd448,64'd512,64'd576,64'd576,64'd640,64'd704);
        check_candidate(1'b0,"two well-formed deltas cannot legalize 64-byte-only pair alignment");
        setup(32'd41,32'd41,64'd384,64'd448,64'd512,64'd512,64'd576,64'd640);
        check_candidate(1'b0,"identical yet fully echoed page epoch is stale");
        setup(32'd41,32'd40,64'd384,64'd448,64'd512,64'd512,64'd576,64'd640);
        check_candidate(1'b0,"authenticatable fields do not legalize backwards epoch");
        setup(32'd0,32'd1,64'd384,64'd448,64'd512,64'd512,64'd576,64'd640);
        check_candidate(1'b0,"zero is not a paid predecessor epoch");

        setup(32'd41,32'd77,
            64'h0000_0000_ffff_ff00,64'h0000_0000_ffff_ff40,64'h0000_0000_ffff_ff80,
            64'h0000_0000_ffff_ff80,64'h0000_0000_ffff_ffc0,64'h0000_0001_0000_0000);
        check_candidate(1'b1,"full 32-bit carry is a legal different scoped pair");
        setup(32'd41,32'hffff_ffff,
            64'hffff_ffff_ffff_fe80,64'hffff_ffff_ffff_fec0,64'hffff_ffff_ffff_ff00,
            64'hffff_ffff_ffff_ff00,64'hffff_ffff_ffff_ff40,64'hffff_ffff_ffff_ff80);
        check_candidate(1'b1,"largest representable aligned pair end and live epoch");
        setup(32'd41,32'd77,
            64'hffff_ffff_ffff_ff00,64'hffff_ffff_ffff_ff40,64'hffff_ffff_ffff_ff80,
            64'hffff_ffff_ffff_ff80,64'hffff_ffff_ffff_ffc0,64'd0);
        check_candidate(1'b0,"second full ticket carries past 64 bits although first fits");

`ifdef P198_TRUE_FOUR_STATE
        setup(32'd41,32'd77,64'd384,64'd448,64'd512,64'd512,64'd576,64'd640);
        controls[16] = 1'bx;
        refuse_unknown("unknown reset is not live");
        controls = SAFE_CONTROLS;
        controls[15] = 1'bz;
        refuse_unknown("unknown current hard diagnostic is not clear");
        controls = SAFE_CONTROLS;
        controls[7] = 1'bx;
        refuse_unknown("unknown original activation flag is not payment");
        controls = SAFE_CONTROLS;
        controls[0] = 1'bz;
        refuse_unknown("unknown queue work is not empty");
        controls = SAFE_CONTROLS;
        ledger_marks[0] = 1'bx;
        refuse_unknown("unknown per-lane metadata payment cannot be virgin");
        ledger_marks = '0;
        activate_report_to_epoch[30] = 1'bz;
        refuse_unknown("unknown paid successor identity cannot match");
        activate_report_to_epoch = 32'd77;
        seal_end[45] = 1'bx;
        refuse_unknown("unknown seal high bits cannot alias");
        seal_end = 64'd512;
        current_epoch[31] = 1'bx;
        refuse_unknown("partially unknown current epoch cannot be compared as known");
        current_epoch = 32'd77;
        current_last[52] = 1'bz;
        refuse_unknown("unknown current full ticket cannot be a successor");
`endif

        setup(32'd41,32'd77,64'd384,64'd448,64'd512,64'd512,64'd576,64'd640);
        check_candidate(1'b1,"pure predicate restores eligibility but creates no owned work");
        $display("P198_SCOPED_POST_REARM_CHECK_PASS checks=%0d known=%0d unknown=%0d",
            checks,checks-unknown_cases,unknown_cases);
        $finish;
    end
endmodule

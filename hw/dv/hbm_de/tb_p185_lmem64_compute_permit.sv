// SPDX-License-Identifier: Apache-2.0
module tb_p185_lmem64_compute_permit;
    logic clk=0, reset=0;
    logic stage_fire=0;
    logic [63:0] stage_ticket=0;
    logic [31:0] stage_epoch=0;
    logic [7:0] stage_tag=0;
    logic stage_a_plain64=0;
    logic completion_fire=0;
    logic [63:0] completion_ticket=0;
    logic [31:0] completion_epoch=0;
    logic [7:0] completion_tag=0;
    logic completion_success=1;
    logic [1:0] completion_b0=0, completion_b1=0;
    logic completion_child=1;
    logic [2:0] completion_ctas=3'b101, completion_notified=3'b101;
    logic [1:0] completion_outcome=0;
    logic [3:0] completion_status=0;
    logic [13:0] completion_a_bytes=64, completion_b_bytes=0, completion_c_bytes=64;
    logic completion_lease_fault=0;
    wire snapshot_valid;
    logic snapshot_ready=0;
    wire [63:0] snapshot_ticket;
    wire [31:0] snapshot_epoch;
    wire [7:0] snapshot_tag;
    wire ineligible, protocol_fault;
    int checks=0;

    VX_dxa_v2_lmem64_compute_permit dut(.*);

    task automatic ck(input bit good,input string why);
        if(!good)$fatal(1,"%s",why);
        ++checks;
    endtask

    task automatic tick();
        #1 clk=1; #1 clk=0; #1;
    endtask

    task automatic restart();
        reset=1;
        stage_fire=0; completion_fire=0; snapshot_ready=0;
        completion_success=1; completion_b0=0; completion_b1=0;
        completion_child=1; completion_ctas=3'b101; completion_notified=3'b101;
        completion_outcome=0; completion_status=0;
        completion_a_bytes=64; completion_b_bytes=0; completion_c_bytes=64;
        completion_lease_fault=0;
        tick();
        reset=0; #1;
        ck(!snapshot_valid && !protocol_fault && !ineligible,"reset scope not clean");
    endtask

    task automatic prepare_stage(input bit second,input bit shape);
        stage_fire=1;
        stage_ticket=second?64'd128:64'd64;
        stage_epoch=second?32'h125:32'h124;
        stage_tag=8'ha7;
        stage_a_plain64=shape;
    endtask

    task automatic stage(input bit second,input bit shape);
        prepare_stage(second,shape);
        tick();
        stage_fire=0;
        ck(!snapshot_valid,"no output from a descriptor stage alone");
    endtask

    task automatic prepare_terminal(input bit second);
        completion_fire=1;
        completion_ticket=second?64'd128:64'd64;
        completion_epoch=second?32'h125:32'h124;
        completion_tag=8'ha7;
        completion_a_bytes=second?14'd12:14'd64;
        completion_c_bytes=completion_a_bytes;
    endtask

    task automatic terminal(input bit second);
        prepare_terminal(second);
        tick();
        completion_fire=0; #1;
    endtask

    task automatic both_staged(input bit shape);
        stage(0,shape);stage(1,0);
    endtask

    task automatic ck_owner();
        ck(snapshot_valid && snapshot_ticket==64'd64
          && snapshot_epoch==32'h124 && snapshot_tag==8'ha7,"wrong held A identity");
    endtask

    initial begin
        restart();both_staged(1);
        prepare_terminal(0); #1;
        ck(!snapshot_valid,"unpaid A presentation minted permit");
        tick();completion_fire=0; #1;
        ck(!snapshot_valid,"B's accepted completion still required");
        prepare_terminal(1); #1;
        ck(!snapshot_valid,"unpaid B presentation minted permit");
        tick();completion_fire=0; #1;
        ck_owner();repeat(3)begin tick();ck_owner();end
        snapshot_ready=1;tick();
        ck(!snapshot_valid && !ineligible && !protocol_fault,"success did not retire one slot");

        restart();both_staged(1);
        completion_success=0;completion_b1=2;terminal(0);
        ck(ineligible && !snapshot_valid && !protocol_fault,"owned A B error did not close");
        completion_success=1;completion_b1=0;terminal(1);
        ck(ineligible && !snapshot_valid,"later benign report reopened failed job");

        restart();both_staged(1);terminal(0);
        completion_b0=2;terminal(1);
        ck(ineligible && !snapshot_valid && !protocol_fault,"owned B error minted permit");

        restart();both_staged(0);terminal(0);terminal(1);
        ck(ineligible && !snapshot_valid && !protocol_fault,"other actual descriptor shape opened path");

        restart();both_staged(1);terminal(0);
        prepare_terminal(1);completion_epoch=32'h124;tick();completion_fire=0;
        ck(ineligible && !snapshot_valid && protocol_fault,"stale B identity admitted");

        restart();stage(0,1);prepare_stage(1,0);prepare_terminal(0);
        tick();stage_fire=0;completion_fire=0;
        ck(ineligible && !snapshot_valid && protocol_fault,"same-edge stage created older terminal debt");

        restart();both_staged(1);terminal(0);terminal(1);ck_owner();
        prepare_terminal(1);tick();completion_fire=0;#1;
        ck_owner();ck(protocol_fault,"unowned late terminal not diagnosed");
        snapshot_ready=1;tick();
        ck(!snapshot_valid && protocol_fault,"late diagnostics broke held retirement");

        $display("P185_LMEM64_COMPUTE_PERMIT_PASS checks=%0d cases=7",checks);
        $finish;
    end
endmodule

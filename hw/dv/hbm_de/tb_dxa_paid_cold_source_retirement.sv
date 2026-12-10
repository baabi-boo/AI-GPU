// SPDX-License-Identifier: Apache-2.0
module tb_dxa_paid_cold_source_retirement;
    logic clk=0,reset,phy_platform_ready,fabric_protocol_fault;
    logic boot_start_valid,boot_start_ready,boot_rsp_valid,boot_rsp_ready;
    logic [31:0] boot_start_id,boot_rsp_id;
    logic [3:0] boot_rsp_status;
    logic [7:0] boot_rsp_committed_beats,boot_rsp_verified_beats;
    logic boot_rsp_fault_addr_valid,boot_mount_fire,boot_mounted,boot_guard_active,boot_quarantined;
    logic [1:0] phy_cmd_valid,phy_cmd_ready,phy_cpl_valid,phy_cpl_ready;
    logic [2:0] phy_cmd_op[2];
    logic [5:0] phy_cmd_token[2],phy_cpl_token[2];
    wire [1:0] phy_witness_fault;
    wire native_debt_clear,source_prepared,source_open,protocol_fault;
    logic source_use_take,retire_valid,retire_job_paid,retire_client_idle,retire_rsp_ready;
    logic [31:0] source_use_epoch,retire_boot_id,retire_epoch;
    wire retire_ready,retire_rsp_valid;
    wire [31:0] retire_rsp_boot_id,retire_rsp_epoch;
    localparam logic [31:0] BOOT=32'h015ac8, JOB_EPOCH=32'h13f2;
    VX_dxa_v2_guarded_cold_source_fence #(.ENABLE_PAID_SOURCE_RETIRE(1'b1)) dut(.*);
    int checks=0;
    task automatic tick;
        #2;clk=1;#2;clk=0;#2;
    endtask
    task automatic check(input logic ok,input string name);
        checks++;
        if(ok!==1'b1) $fatal(1,"%s open=%b debtclear=%b fault=%b",name,source_open,native_debt_clear,protocol_fault);
    endtask
    task automatic start;
        reset=1;
        {fabric_protocol_fault,boot_start_valid,boot_rsp_valid,boot_rsp_ready,boot_rsp_status,
         boot_rsp_fault_addr_valid,boot_mount_fire,boot_mounted,boot_guard_active,boot_quarantined,
         phy_cmd_valid,phy_cpl_valid,source_use_take,retire_valid,retire_job_paid,retire_client_idle,retire_rsp_ready,
         boot_start_id,boot_rsp_id,boot_rsp_committed_beats,boot_rsp_verified_beats,
         source_use_epoch,retire_boot_id,retire_epoch}='0;
        phy_platform_ready=1;boot_start_ready=1;phy_cmd_ready=3;phy_cpl_ready=3;
        phy_cmd_op='{default:0};phy_cmd_token='{default:0};phy_cpl_token='{default:0};
        tick();reset=0;tick();
        boot_start_valid=1;boot_start_id=BOOT;tick();boot_start_valid=0;
        boot_rsp_valid=1;boot_rsp_ready=1;boot_rsp_id=BOOT;
        boot_rsp_committed_beats=3;boot_rsp_verified_beats=3;boot_mount_fire=1;
        tick();boot_rsp_valid=0;boot_mount_fire=0;boot_mounted=1;tick();
        check(source_open && source_prepared && native_debt_clear && phy_witness_fault==0 && !protocol_fault,
              "did not obtain the original paid boot");
        source_use_epoch=JOB_EPOCH;source_use_take=1;tick();source_use_take=0;
        retire_boot_id=BOOT;retire_epoch=JOB_EPOCH;#1;
        check(source_open && !retire_ready && !retire_rsp_valid && !protocol_fault,
              "accepted source use alone authorized retirement");
    endtask
    initial begin
        start();
        retire_valid=1;retire_job_paid=1;retire_client_idle=0;
        repeat(4) begin tick();check(source_open && !retire_ready && !retire_rsp_valid && !protocol_fault,
                                    "nonidle source completed close");end
        retire_client_idle=1;phy_cmd_ready[0]=0;phy_cmd_valid=1;
        phy_cmd_op[0]=2;phy_cmd_token[0]=6'h24;
        repeat(3) begin
            tick();
            check(source_open && !retire_ready && !retire_rsp_valid && native_debt_clear && !protocol_fault,
                  "stalled real data offer escaped prior acceptance-only drain check");
        end
        phy_cmd_ready[0]=1;#1;
        check(!retire_ready && !native_debt_clear,"same-edge accepted read did not interlock retirement");
        tick();phy_cmd_valid=0;
        repeat(4) begin tick();check(source_open && !retire_ready && !retire_rsp_valid && !native_debt_clear,
                                    "accepted read debt did not block close");end
        phy_cpl_ready[0]=0;phy_cpl_valid=1;phy_cpl_token[0]=6'h24;
        repeat(3) begin
            tick();
            check(!retire_ready && !native_debt_clear && !protocol_fault,
                  "held lower completion allowed source retirement");
        end
        phy_cpl_ready[0]=1;#1;
        check(!retire_ready,"unpaid old read allowed premature close");
        tick();phy_cpl_valid=0;#1;
        check(retire_ready && native_debt_clear && source_open && !retire_rsp_valid,
              "authentic reply did not drain prior debt");
        tick();retire_valid=0;#1;
        check(retire_rsp_valid && retire_rsp_boot_id==BOOT && retire_rsp_epoch==JOB_EPOCH &&
              source_prepared && !source_open && !protocol_fault,"typed logical close not held");
        retire_boot_id=0;retire_epoch=0;retire_job_paid=0;
        repeat(5) begin tick();check(retire_rsp_valid && retire_rsp_boot_id==BOOT && retire_rsp_epoch==JOB_EPOCH,
                                    "old source close metadata changed under hold");end
        retire_rsp_ready=1;tick();retire_rsp_ready=0;
        check(!retire_ready && !retire_rsp_valid && !source_open && source_prepared && !protocol_fault,
              "paid logical retirement reopened source admission");

        start();
        retire_boot_id=BOOT+1;retire_epoch=JOB_EPOCH;retire_valid=1;retire_job_paid=1;retire_client_idle=1;
        #1;check(!retire_ready,"wrong boot ID reached terminal acceptance");
        tick();retire_valid=0;
        check(protocol_fault && source_prepared && !source_open && !retire_rsp_valid,
              "wrong boot ID fabricated a typed source retirement");
        start();
        retire_valid=1;retire_job_paid=1;retire_client_idle=1;
        phy_cpl_ready[0]=0;phy_cpl_valid=1;phy_cpl_token[0]=6'h21;
        #1;check(!retire_ready && native_debt_clear && !protocol_fault,
                 "offered completion could pay source close without being observed");
        tick();
        check(!retire_rsp_valid && source_open && !protocol_fault,
              "held lower echo cannot fabricate source close");

        start();
        retire_epoch=JOB_EPOCH+1;retire_valid=1;retire_job_paid=1;retire_client_idle=1;
        #1;check(!retire_ready,"wrong job epoch reached terminal acceptance");
        tick();retire_valid=0;
        check(protocol_fault && source_prepared && !source_open && !retire_rsp_valid,
              "wrong job epoch fabricated a typed source retirement");
        $display("P228_COLD_SOURCE_PAID_RETIRE_PASS checks=%0d cases=4",checks);
        $finish;
    end
endmodule

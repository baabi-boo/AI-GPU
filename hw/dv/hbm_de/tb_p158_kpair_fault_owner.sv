// SPDX-License-Identifier: Apache-2.0
module tb_p158_kpair_fault_owner;
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;
    logic clk, reset, published, source_protocol_fault, cmd_valid, rsp_ready;
    logic ld_terminal_allow, array_terminal_allow, ld_ready, ld_rsp_valid, ld_rsp_last;
    logic ld_rsp_ecc_ce, ld_rsp_ecc_ue, uop_ready, out_valid;
    logic [31:0] published_epoch, cmd_epoch;
    logic [7:0] cmd_desc_id, ld_rsp_tag, ld_rsp_lane_mask, out_desc_id;
    tmem_status_e ld_rsp_status;
    logic [7:0][63:0] ld_rsp_data;
    logic [3:0][3:0][31:0] d_tile_out;
    tcu_v2_fp_flags_t flags_out;

    wire cmd_ready, rsp_valid, rsp_array_paid, busy, parked, protocol_fault;
    wire [7:0] rsp_desc_id;
    wire [31:0] rsp_epoch;
    wire [1:0] rsp_status, rsp_ld_paid, rsp_ld_ecc_ce, rsp_ld_ecc_ue, rsp_uop_paid;
    wire [3:0][3:0][31:0] rsp_d_tile;
    tcu_v2_fp_flags_t rsp_flags;
    tmem_status_e [1:0] rsp_ld_status;
    wire ld_valid, ld_rsp_ready, uop_valid, out_ready;
    wire [TMEM_TAG_W-1:0] ld_tag;
    wire [TMEM_ROW_W-1:0] ld_row;
    wire [TMEM_COL_W-1:0] ld_col;
    tcu_v2_uop_t uop_in;
    wire [3:0][255:0] a_tile_in,b_tile_in;
    wire [3:0][7:0] scale_a_in,scale_b_in;
    wire [3:0][3:0][31:0] c_tile_in;
    wire [3:0][31:0] bias_in;
    int unsigned checks;
    localparam logic [31:0] EPOCH=32'h81abcdef;
    localparam logic [7:0] TAG=8'hab;
    VX_dxa_v2_tmem_i8_kpair_consumer dut(.*);

    task automatic ck(input logic ok,input string reason);
        ++checks;
        if(ok!==1'b1) $fatal(1,"P158 leaf check %d: %s",checks,reason);
    endtask
    task automatic tick;
        #1;clk=1;
        #1;clk=0;
        #1;
    endtask
    task automatic reset_all;
        reset=1;published=1;source_protocol_fault=0;cmd_valid=0;rsp_ready=0;
        published_epoch=EPOCH;cmd_epoch=EPOCH;cmd_desc_id=TAG;
        ld_terminal_allow=1;array_terminal_allow=1;
        ld_ready=0;ld_rsp_valid=0;ld_rsp_tag='0;ld_rsp_status=TMEM_STATUS_OK;
        ld_rsp_data='0;ld_rsp_lane_mask='1;ld_rsp_last=1;ld_rsp_ecc_ce=0;ld_rsp_ecc_ue=0;
        uop_ready=0;out_valid=0;out_desc_id=TAG;d_tile_out='1;flags_out='1;
        tick();
        ck(!busy&&!parked&&!cmd_ready&&!rsp_valid&&!protocol_fault,"reset exposed a public or fault state");
        reset=0;#1;
    endtask
    task automatic claim;
        cmd_epoch=EPOCH^32'h80000000;cmd_valid=0;#1;
        ck(!cmd_ready&&!protocol_fault&&!busy,"foreign full-width epoch was accepted or raised a fault");
        tick();
        cmd_epoch=EPOCH;cmd_valid=1;#1;
        ck(cmd_ready,"exact current epoch and descriptor cannot pay");
        tick();cmd_valid=0;#1;
        ck(busy&&!cmd_ready&&ld_valid&&!ld_rsp_ready,"missing registered lower load offer");
    endtask
    task automatic load_issue(input logic upper);
        ck(ld_valid&&ld_tag==(TAG^(upper?8'h80:8'h00))&&ld_col=='0&&
           ld_row==(upper?TMEM_ROW_W'(6):TMEM_ROW_W'(3))&&!ld_rsp_ready,
           "wrong load tag/geometry or accepted before debt");
        ld_ready=1;tick();ld_ready=0;#1;
        ck(!ld_valid&&!uop_valid,"native K slipped before loads pay");
    endtask
    task automatic pay(input logic upper);
        ld_rsp_tag=TAG^(upper?8'h80:8'h00);
        for(int j=0;j<8;++j)
            ld_rsp_data[j]={8{8'(j)+(upper?8'd16:8'd1)}};
        ld_rsp_valid=1;#1;
        ck(ld_rsp_ready&&!uop_valid,"exact lower/upper terminal did not independently pay");
        tick();ld_rsp_valid=0;#1;
    endtask
    task automatic k_shape(input logic second);
        tcu_v2_uop_t expected;
        expected='{desc_id:TAG,step_m:4'd0,step_n:4'd0,step_k:8'(second),
            fmt_a:TCU_V2_FMT_INT8,fmt_b:TCU_V2_FMT_INT8,fmt_d:TCU_V2_FMT_I32,
            scale_fmt:TCU_V2_SCALE_NONE,rm:TCU_V2_RM_RNE,act:TCU_V2_ACT_NONE,
            is_first_k:!second,is_last_k:second,accum_en:1'b0,bias_en:1'b0,sparse_en:1'b0,int_saturate:1'b0,
            clamp_min_fp32:32'd0,clamp_max_fp32:32'd0};
        ck(uop_valid&&uop_in===expected,"already owned K descriptor, direction or data format changed");
        ck(scale_a_in=='0&&scale_b_in=='0&&c_tile_in=='0&&bias_in=='0,
           "unused operand formats became visible through fault drain");
        for(int i=0;i<4;++i)
            for(int k=0;k<8;++k)
                ck(a_tile_in[i][k*32+:32]==(second?32'd16:32'd1)+32'(i)&&
                   b_tile_in[i][k*32+:32]==(second?32'd20:32'd5)+32'(i),
                   "captured original operands were lost behind the fault");
    endtask
    task automatic protocol_report;
        ck(rsp_valid&&rsp_epoch==EPOCH&&rsp_desc_id==TAG&&rsp_status==2'd2&&
           rsp_ld_paid==2'b11&&rsp_uop_paid==2'b11&&rsp_array_paid&&rsp_d_tile=='0&&rsp_flags=='0&&
           rsp_ld_status=='0&&rsp_ld_ecc_ue==0&&rsp_ld_ecc_ce==0&&busy&&parked&&protocol_fault,
           "late fault changed receipts, hid booked work or presented a healthy result");
    endtask

    initial begin
        clk=0;
        reset_all();claim();load_issue(0);pay(0);load_issue(1);pay(1);
        k_shape(0);
        tick(); // first offer was truly exposed with uop_ready low
        source_protocol_fault=1;#1;
        k_shape(0);
        ck(protocol_fault&&!rsp_valid,"late source fault deleted or completed an owed K0");
        uop_ready=1;tick();uop_ready=0;#1;
        k_shape(1);tick();k_shape(1);
        ck(!out_ready&&!rsp_valid,"unaccepted K1 yielded a result");
        uop_ready=1;tick();uop_ready=0;#1;
        out_valid=1;array_terminal_allow=0;#1;
        ck(!out_ready&&!rsp_valid,"matching final could not stay independently held");
        tick();array_terminal_allow=1;#1;
        ck(out_ready&&!rsp_valid,"older final could not legally drain");
        tick();out_valid=0;#1;
        protocol_report();tick();protocol_report();
        rsp_ready=1;tick();rsp_ready=0;#1;
        ck(!rsp_valid&&parked&&!busy&&!cmd_ready,"paid protocol receipt did not park cleanly");

        reset_all();claim();load_issue(0);
        ld_rsp_tag=TAG^8'h80;ld_rsp_valid=1;#1;
        ck(!ld_rsp_ready&&protocol_fault&&!uop_valid&&!rsp_valid,"foreign upper terminal advanced lower debt");
        tick();ld_rsp_valid=0;ld_rsp_tag=TAG;ld_rsp_valid=1;#1;
        ck(!ld_rsp_ready&&!rsp_valid&&!uop_valid&&parked,"quarantined lower debt was silently reaccepted");
        tick();
        $display("PASS p158_kpair_fault_owner checks=%0d",checks);
        $finish;
    end
endmodule

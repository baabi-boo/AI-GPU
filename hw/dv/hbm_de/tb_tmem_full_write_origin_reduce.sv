// SPDX-License-Identifier: Apache-2.0
module tb_tmem_full_write_origin_reduce;
    logic reset;
    logic [2:0] commit_valid, lane_accepted, lane_stock_owner;
    logic [2:0][1:0] lane_bank;
    logic [2:0][7:0] lane_owner_token, lane_byte_enable, owner_token;
    logic [2:0] owner_valid, owner_conflict;
    int checks=0;
    VX_tmem_full_write_origin_reduce #(.BANKS(3),.LANES(3)) dut(.*);
    task automatic expect_origin(input logic [2:0] val,conf,
                           input logic [2:0][7:0] tag,input string why);
        #1;
        checks++;
        if (owner_valid!==val || owner_conflict!==conf || owner_token!==tag) $fatal(1,"%s",why);
    endtask
    initial begin
        reset=0;
        commit_valid=3'b101;lane_accepted=3'b111;
        lane_stock_owner=3'b111;lane_bank={2'd2,2'd0,2'd0};
        lane_owner_token={8'h13,8'hb2,8'hb2};lane_byte_enable={8'hff,8'h0f,8'hf0};
        expect_origin(3'b101,0,{8'h13,8'd0,8'hb2},"same-owner overlap and independently owned bank");
        lane_owner_token[1]=8'h32;
        expect_origin(3'b100,3'b001,{8'h13,8'd0,8'd0},"stale different-owner fragment cannot certify merged bank");
        lane_owner_token[1]=8'hb2;
        lane_stock_owner[1]=0;
        expect_origin(3'b100,3'b001,{8'h13,8'd0,8'd0},"MMA/non-ST contribution makes identity unprovable");
        lane_byte_enable[1]=0;
        expect_origin(3'b101,0,{8'h13,8'd0,8'hb2},"zero-mask accepted lane did not contribute data");
        lane_byte_enable[1]=8'h0f;lane_accepted[1]=0;
        expect_origin(3'b101,0,{8'h13,8'd0,8'hb2},"offered-only lane must not enter the provenance");
        commit_valid=3'b111;
        expect_origin(3'b101,3'b010,{8'h13,8'd0,8'hb2},"a commit with no participating accepted lane has no owner");
        lane_bank[2]=2'd3;
        expect_origin(0,3'b111,0,"illegal bank cannot silently certify any possible bank");
 `ifdef P232_FOUR_STATE
        lane_bank[2]=2'd2;
        lane_byte_enable[2]=8'bxxxx_1111;
        expect_origin(3'b001,3'b110,{8'd0,8'd0,8'hb2},"unknown accepted live mask cannot confer bank provenance");
        lane_byte_enable[2]=0;
        expect_origin(3'b001,3'b110,{8'd0,8'd0,8'hb2},"known accepted zero mask contributes no data to bank2");
        lane_byte_enable[2]=8'hff; lane_owner_token[2]=8'b000x_0011;
        expect_origin(3'b001,3'b110,{8'd0,8'd0,8'hb2},"valid unknown owner token fail-closes corresponding bank");
 `endif
        reset=1;
        expect_origin(0,0,0,"reset masks the operator without changing real bank flow");
        $display("P232_FULL_WRITE_ORIGIN_REDUCE_PASS checks=%0d",checks);
        $finish;
    end
endmodule

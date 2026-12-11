// SPDX-License-Identifier: Apache-2.0
module tb_tmem_write_arbiter_origin;
    logic clk=0,reset,write_slot_free,store_identity_valid,registered_write_is_mma;
    logic [2:0] store_valid,store_ready,registered_write_valid;
    logic [12:0] store_identity;
    wire origin_valid;
    wire [12:0] origin_token;
    int checks=0;
    VX_tmem_write_arbiter_origin #(.LANES(3)) dut(.*);
    task automatic tick;
        #1;clk=1;#1;clk=0;#1;
    endtask
    task automatic expect_owner(input logic valid,input logic [12:0] token);
        ++checks;
        if (origin_valid !== valid || origin_token !== token)
            $fatal(1,"origin evidence %0d: %b %h",checks,origin_valid,origin_token);
    endtask
    initial begin
        reset=1;write_slot_free=1;registered_write_is_mma=0;
        store_valid=0;store_ready=0;store_identity_valid=0;store_identity=0;registered_write_valid=0;
        tick();expect_owner(0,0);reset=0;
        store_valid=3'b011;store_ready=3'b111;store_identity_valid=1;store_identity=13'h122;
        tick();registered_write_valid=3'b011;#1;expect_owner(1,13'h122);
        write_slot_free=0;store_ready=0;store_identity=13'h1a3;
        tick();registered_write_valid=3'b010;#1;expect_owner(1,13'h122);
        registered_write_is_mma=1;#1;expect_owner(0,0);
        write_slot_free=1;store_ready=0;tick();registered_write_is_mma=0;#1;expect_owner(0,0);
        store_ready=3'b111;tick();expect_owner(1,13'h1a3);
        registered_write_valid=3'b01x;#1;expect_owner(0,0);
        registered_write_valid=3'b010;write_slot_free=1'bx;tick();expect_owner(0,0);
        $display("P233_WRITE_ORIGIN_UNIT_PASS checks=%0d",checks);
        $finish;
    end
endmodule

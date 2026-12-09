#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check the independent original WRITE_MEDIA close option on the actual binder."""
import argparse
from hashlib import sha256
from pathlib import Path

SOURCE="6c0d3ca2128d43d4b1e738941e3cde1a4c1bc8ad6f5150cad241c488fed6b1ed"
TOP="tb_verified_export_close_bind"
CHECKS=r'''
    task automatic open_export;
        export_valid=1; export_ready=1; tick(); export_valid=0; export_ready=0;
        check(!close_valid && !identity_fault,"export booking alone authorized the close");
        export_rsp_status=4; export_rsp_verified_bytes=0; export_rsp_write_paid=1;
        export_rsp_write_status=5; export_rsp_write_error=1; export_rsp_write_corrected=0;
    endtask

    task automatic pay_export;
        export_rsp_valid=1; export_rsp_ready=1; tick();
        export_rsp_valid=0; export_rsp_ready=0;
    endtask

    initial begin
        clean(); open_export();
        export_rsp_valid=1;
        repeat(4) begin
            tick(); check(!close_valid && !identity_fault,"held WRITE_MEDIA report was not paid");
        end
        pay_export();
        if (ACTIVE) begin
            repeat(4) begin close_tuple(); tick(); end
            close_ready=1; tick(); check(!close_valid && !identity_fault,"WRITE_MEDIA close duplicated");
            write_grant_live=0; tick(); check(!identity_fault,"paid close invalidated itself");
            verify_valid=1; verify_ready=1; tick();
            check(!close_valid && identity_fault,"early write failure incorrectly armed verification");
        end else
            check(!close_valid && !identity_fault,"default enables WRITE_MEDIA cleanup");

        if (ACTIVE) begin
            clean(); open_export(); export_rsp_write_paid=0; pay_export();
            check(!close_valid && identity_fault,"WRITE_MEDIA without the paid native write was accepted");

            clean(); open_export(); export_rsp_write_error=0; pay_export();
            check(!close_valid && identity_fault,"WRITE_MEDIA with a false native error was accepted");

            clean(); open_export(); export_rsp_write_corrected=1; pay_export();
            check(!close_valid && identity_fault,"WRITE_MEDIA with a corrected flag was accepted");

            clean(); open_export(); export_rsp_write_status=0; pay_export();
            check(!close_valid && identity_fault,"WRITE_MEDIA with a native OK status was accepted");

            clean(); open_export(); export_rsp_verified_bytes=64; pay_export();
            check(!close_valid && identity_fault,"WRITE_MEDIA claimed output data");

            clean(); open_export(); export_rsp_tag=8'h9a; pay_export();
            check(!close_valid && identity_fault,"foreign export tag authorized the close");

            clean(); open_export(); export_rsp_dst=64'h100000300; pay_export();
            check(!close_valid && identity_fault,"truncated export address authorized the close");

            clean(); open_export(); source_end=64'h280; pay_export();
            check(!close_valid && identity_fault,"different source booking authorized the close");

            clean(); open_export(); independent_fault=1; pay_export();
            check(!close_valid && identity_fault,"independent fault did not suppress new authority");

            clean(); open_export(); export_rsp_status=5; pay_export();
            check(!close_valid,"protocol failure authorized cleanup");

            clean(); earned_verify(); expose(); pay(); close_tuple();
            check(!identity_fault,"early WRITE_MEDIA option changed healthy verified cleanup");
        end
        $display("P214_PAID_WRITE_MEDIA_CLOSE_PASS enabled=%0d checks=%0d cases=%0d",ACTIVE,checks,cases);
        $finish;
    end
endmodule
'''


def one(s,old,new):
    if s.count(old)!=1:
        raise ValueError(f"expected one fixture anchor {old!r}")
    return s.replace(old,new,1)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--enable",action="store_true")
    a=p.parse_args()
    raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=SOURCE:
        raise ValueError("expected the exact published P212 binder fixture")
    s=one(raw.decode(),"    VX_dxa_v2_verified_export_close_bind dut (.*);",
          f"    localparam bit ACTIVE=1'b{int(a.enable)};\n"
          "    VX_dxa_v2_verified_export_close_bind #(.ALLOW_EXPORT_WRITE_MEDIA_CLOSE(ACTIVE)) dut (.*);")
    s=one(s,"        source_end=64'h300; verify_rsp_tag",
          """        {export_rsp_tag,export_rsp_dst}={8'h9b,64'h300};
        {export_rsp_status,export_rsp_write_status,export_rsp_verified_bytes}={3'd0,3'd0,7'd64};
        {export_rsp_write_paid,export_rsp_write_error,export_rsp_write_corrected}=3'b100;
        source_end=64'h300; verify_rsp_tag""")
    start=s.index("    initial begin\n        clean();earned_verify();expose();pay();")
    with a.out.open("x") as output:
        output.write(s[:start]+CHECKS)


if __name__=="__main__":
    main()

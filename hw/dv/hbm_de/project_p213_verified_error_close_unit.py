#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Directed opted-in binder checks for real paid read errors."""
import argparse
from pathlib import Path

ADDED=r'''
    task automatic reviewed_error(input logic[2:0] code,input logic[2:0] detail,
                                  input logic er,input logic corrected);
        verify_rsp_status=code;
        verify_rsp_verified_bytes=0;
        verify_rsp_read_status=detail;
        verify_rsp_read_error=er;
        verify_rsp_read_corrected=corrected;
    endtask

    initial begin
        clean();earned_verify();reviewed_error(1,0,0,0);expose();pay();
        close_tuple();check(!identity_fault,"well-formed paid mismatch failed independent cleanup");

        clean();earned_verify();reviewed_error(2,5,1,0);expose();pay();
        close_tuple();check(!identity_fault,"owned paid media error failed independent cleanup");

        clean();earned_verify();reviewed_error(3,0,0,1);expose();pay();
        close_tuple();check(!identity_fault,"paid corrected read failed independent cleanup");

        clean();earned_verify();reviewed_error(2,5,0,0);expose();pay();
        check(!close_valid&&identity_fault,"declared media error without native error was authorized");

        clean();earned_verify();reviewed_error(1,0,0,0);verify_rsp_read_paid=0;expose();pay();
        check(!close_valid&&identity_fault,"typed error without paid read was authorized");

        clean();earned_verify();reviewed_error(5,0,0,0);expose();pay();
        check(!close_valid,"unqualified protocol result authorized cleanup");

        clean();earned_verify();reviewed_error(1,0,0,0);verify_rsp_tag=8'h53;expose();pay();
        check(!close_valid&&identity_fault,"different error identity authorized active write scope");

        clean();earned_verify();expose();pay();
        close_tuple();check(!identity_fault,"default valid MATCH semantics changed");
        $display("P213_VERIFIED_ERROR_CLOSE_BIND_PASS checks=%0d cases=%0d",checks,cases);
        $finish;
    end
endmodule
'''


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args();s=a.source.read_text()
    original="    VX_dxa_v2_verified_export_close_bind dut (.*);"
    if s.count(original)!=1:
        raise ValueError("expected the exact P212 binder fixture")
    s=s.replace(original,"    VX_dxa_v2_verified_export_close_bind #(.ALLOW_VERIFIED_READ_ERROR_CLOSE(1'b1)) dut (.*);")
    original="        verify_rsp_read_status=0; verify_rsp_read_error=0;"
    if s.count(original)!=1:
        raise ValueError("expected the exact P212 clean fixture")
    s=s.replace(original,original+" verify_rsp_read_corrected=0; verify_rsp_read_paid=1;")
    start=s.index("    initial begin\n        clean();earned_verify();expose();pay();")
    with a.out.open("x") as out:
        out.write(s[:start]+ADDED)


if __name__=="__main__":
    main()

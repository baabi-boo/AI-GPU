#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Measure stock guard ECC outcomes for one caller-owned modeled codeword."""
import argparse
from pathlib import Path
import subprocess


def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("--wide",type=Path,required=True)
    p.add_argument("--fixtures",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    exe=a.wide.resolve(strict=True)
    a.out.mkdir()
    out=a.out.resolve()
    pair=("a.le128","a.payload","b.le128","b.payload")
    for n in pair:
        with (out/n).open("xb") as f:f.write((a.fixtures/n).read_bytes())
    checks=runs=0

    def ck(good,message):
        nonlocal checks
        if not good:
            raise AssertionError(message)
        checks+=1

    def run(name,rc,*args):
        nonlocal runs
        r=subprocess.run((exe,*pair,*args),cwd=out,capture_output=True,check=False,timeout=60)
        runs+=1
        for suffix,value in (("stdout",r.stdout),("stderr",r.stderr)):
            with (out/(name+"."+suffix)).open("xb") as f:f.write(value)
        ck(r.returncode==rc,f"{name}: exit {r.returncode}: {r.stdout!r}, {r.stderr!r}")
        ck(not r.stderr,f"{name}: unexpected stderr")
        return r.stdout.decode("ascii").splitlines()

    def fields(row,mode,**expected):
        head,*items=row.split()
        ck(head==mode,"wrong row type: "+row)
        values=dict(s.split("=",1) for s in items)
        ck(len(values)==len(items),"duplicate receipt field: "+row)
        for name,value in expected.items():
            ck(values.get(name)==str(value),f"{mode}.{name}: {values.get(name)}, not {value}")

    clean=run("clean",0)
    ck(len(clean)==9,"plain baseline readback missing")
    fields(clean[0],"SUMMARY",result="complete",device_error=0,completion_b=4,lsu_rows=16)
    one=run("corrected-a",0,"--model-ecc-single","0x340")
    ck(one[:-1]==clean,"single error changed clean stock receipt or exact CTA readback")
    fields(one[-1],"FAULT",ecc_address="0x340",bits=1,paid=1,corrected=1,guard_error=0)

    unhit=run("unhit-address",0,"--model-ecc-single","0x200")
    ck(unhit[:-1]==clean,"unused beat changed the clean output")
    fields(unhit[-1],"FAULT",ecc_address="0x200",bits=1,paid=0,corrected=0,guard_error=0)

    for name,address,failed,a_bytes,b_bytes in (
        ("double-a","0x340",0,80,95),
        ("double-b","0x5c0",1,96,0),
    ):
        fault=run(name,3,"--model-ecc-double",address)
        ck(len(fault)==6,"unexpected stock completion shape after detected double error")
        ck(not any(row.startswith("READBACK ") for row in fault),"detected double error exposed LSU readback")
        fields(fault[-1],"FAULT",ecc_address=address,bits=2,paid=1,corrected=0,guard_error=1)
        # The physical pin model returned codeword data, not an error flag.
        fields(fault[0],"SUMMARY",result="rejected",device_error=0,completion_b=4,lsu_rows=0,
               staged=128,qualified=128,retired=128,live=0)
        for slot,n in enumerate((a_bytes,b_bytes)):
            err=slot==failed
            fields(fault[2+2*slot],"REPORT",slot=slot,success=int(not err),b0=0,b1=0,
                   child=1,mask=5,notified=5,outcome=2 if err else 0,status=3 if err else 0,
                   bytes=f"{n},0,{n}",lease_fault=0)

    invalid=run("misaligned",2,"--model-ecc-double","0x341")
    ck(len(invalid)==1,"invalid address should never start the stock model")
    fields(invalid[0],"SUMMARY",result="malformed-input",cycles=0,device_read=0,device_error=0,lsu_rows=0)
    print(f"PASS p184_dxa_modeled_ecc checks={checks} runs={runs}")


if __name__=="__main__":
    main()

#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check an explicit media fault reaches the original stock modeled receipt."""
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
    cases=("a.le128","a.payload","b.le128","b.payload")
    for n in cases:
        data=(a.fixtures/n).read_bytes()
        with (out/n).open("xb") as f:f.write(data)
    checks=runs=0

    def ck(good,message):
        nonlocal checks
        if not good:
            raise AssertionError(message)
        checks+=1

    def run(n,rc,*args):
        nonlocal runs
        r=subprocess.run((exe,*cases,*args),capture_output=True,cwd=out,check=False,timeout=60)
        runs+=1
        for ext,value in (("stdout",r.stdout),("stderr",r.stderr)):
            with (out/(n+"."+ext)).open("xb") as f:f.write(value)
        ck(r.returncode==rc,f"{n}: exit {r.returncode}: {r.stdout!r}, {r.stderr!r}")
        ck(not r.stderr,n+" emitted unexpected stderr")
        return r.stdout.decode("ascii").splitlines()

    def fields(row,kind,**expected):
        label,*pairs=row.split()
        ck(label==kind,"wrong receipt kind: "+row)
        results=dict(v.split("=",1) for v in pairs)
        ck(len(results)==len(pairs),"duplicate field: "+row)
        for key,want in expected.items():
            ck(results.get(key)==str(want),f"{kind}.{key}: {results.get(key)}, not {want}")
        return results

    clean=run("clean",0)
    ck(len(clean)==9,"default output should remain an ordinary complete batch")
    fields(clean[0],"SUMMARY",result="complete",device_error=0,completion_b=4,lsu_rows=16)
    unhit=run("unhit",0,"--model-read-error","512")
    ck(unhit[:-1]==clean,"arming an unused address changed the stock path")
    fields(unhit[-1],"FAULT",address="0x200",paid=0)

    invalid=run("misaligned",2,"--model-read-error","0x341")
    ck(len(invalid)==1,"unaligned address should stop before a modeled fault")
    fields(invalid[0],"SUMMARY",result="malformed-input",cycles=0,device_read=0,
           device_write=0,device_error=0,completion_b=0,lsu_rows=0)
    invalid=run("exclusive-end",2,"--model-read-error","0x380")
    ck(len(invalid)==1,"exclusive end should stop before a modeled fault")
    fields(invalid[0],"SUMMARY",result="malformed-input",cycles=0,device_read=0,
           device_write=0,device_error=0,completion_b=0,lsu_rows=0)

    for label,address,failed,a_bytes,b_bytes in (
        ("slot-a-later-beat","0x340",0,80,95),
        ("slot-b-first-beat","0x5c0",1,96,0),
    ):
        fault=run(label,3,"--model-read-error",address)
        ck(len(fault)==6,"both original reports should survive without final readback")
        fields(fault[-1],"FAULT",address=address,paid=1)
        fields(fault[0],"SUMMARY",result="rejected",device_error=1,completion_b=4,
               lsu_rows=0,staged=128,qualified=128,retired=128,live=0)
        ck(all(not row.startswith("READBACK ") for row in fault),
           "a failed group may retain acknowledgments but not expose final readbacks")
        for slot,n in enumerate((a_bytes,b_bytes)):
            error=slot==failed
            fields(fault[1+2*slot],"INGEST",slot=slot,status=0,beats=2,staged=1)
            fields(fault[2+2*slot],"REPORT",slot=slot,success=int(not error),b0=0,b1=0,
                   child=1,mask=5,notified=5,status=3 if error else 0,
                   outcome=2 if error else 0,bytes=f"{n},0,{n}",lease_fault=0)
    print(f"PASS p182_dxa_modeled_read_error checks={checks} runs={runs}")


if __name__=="__main__":
    main()

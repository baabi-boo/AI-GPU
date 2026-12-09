#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Use real stock B handshakes to distinguish outer failure and inner success."""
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
        data=(a.fixtures/n).read_bytes()
        with (out/n).open("xb") as f:f.write(data)
    checks=runs=0

    def ck(value,message):
        nonlocal checks
        if not value:
            raise AssertionError(message)
        checks+=1

    def run(label,rc,*args):
        nonlocal runs
        r=subprocess.run((exe,*pair,*args),cwd=out,capture_output=True,check=False,timeout=60)
        runs+=1
        for ext,value in (("stdout",r.stdout),("stderr",r.stderr)):
            with (out/(label+"."+ext)).open("xb") as f:f.write(value)
        ck(r.returncode==rc,f"{label}: exit {r.returncode}: {r.stdout!r}, {r.stderr!r}")
        ck(bool(r.stderr)==(rc==2),f"{label}: stderr contract changed")
        return r.stdout.decode("ascii").splitlines()

    def fields(row,kind,**expected):
        label,*pairs=row.split()
        ck(label==kind,"wrong result type: "+row)
        got=dict(v.split("=",1) for v in pairs)
        ck(len(got)==len(pairs),"duplicate field: "+row)
        for key,want in expected.items():
            ck(got.get(key)==str(want),f"{kind}.{key}: {got.get(key)}, not {want}")

    source_a=(a.fixtures/"plain-a.bin").read_bytes()
    clean=run("clean",0)
    ck(len(clean)==9,"no-option batch must expose both CTA readbacks")
    fields(clean[0],"SUMMARY",result="complete",device_error=0,completion_b=4,lsu_rows=16,retired=128,live=0)
    for slot,want in ((0,source_a),(1,bytes.fromhex("63d217950b")*19)):
        for row,cta in ((3,0),(4,2)):
            fields(clean[row+4*slot],"READBACK",slot=slot,cta=cta,bytes=want.hex())
    for n in (0,5):
        bad=run(f"bad-{n}",2,"--model-completion-error",str(n))
        ck(not bad,"invalid selector must not run a batch")

    for n in range(1,5):
        lines=run(f"ordinal-{n}",3,"--model-completion-error",str(n))
        late=n>2
        ck(len(lines)==(6 if late else 5),"unexpected stock report count")
        fields(lines[-1],"FAULT",completion_ordinal=n,paid=1)
        fields(lines[0],"SUMMARY",result="rejected",device_error=0,lsu_rows=0,
               staged=128,qualified=128,retired=64 if late else 0,live=2 if late else 3,
               completion_b=4 if late else 2,device_write=4 if late else 2)
        fields(lines[1],"INGEST",slot=0,status=0,staged=1)
        fields(lines[3],"INGEST",slot=1,status=0,staged=1)
        ck(not any(row.startswith("READBACK ") for row in lines),"outer failure must not expose final LSU reads")
        for slot in range(2 if late else 1):
            failing=slot==int(late)
            fields(lines[2+2*slot],"REPORT",slot=slot,success=int(not failing),
                b0=2 if failing and n%2 else 0,b1=2 if failing and not n%2 else 0,
                child=1,mask=5,notified=5,outcome=0,status=0,lease_fault=0,
                bytes="96,0,96" if slot==0 else "95,0,95")

    print(f"PASS p183_dxa_modeled_completion_error checks={checks} runs={runs}")


if __name__=="__main__":
    main()

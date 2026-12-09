#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Drive real host-authored descriptors/payloads into the stock INT8 chain."""
import argparse
from pathlib import Path
import subprocess


def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for name in ("author","builder","simulator","out"):
        p.add_argument("--"+name,required=True,type=Path)
    a=p.parse_args()
    exe={k:getattr(a,k).resolve(strict=True) for k in ("author","builder","simulator")}
    out=a.out.resolve()
    out.mkdir()
    checks=runs=0

    def ck(good,message):
        nonlocal checks
        if not good:raise AssertionError(message)
        checks+=1

    def put(name,data):
        with (out/name).open("xb") as fd:fd.write(data)
        return name

    def run(name,tool,code,*arguments):
        nonlocal runs
        result=subprocess.run((exe[tool],*arguments),cwd=out,capture_output=True,check=False,timeout=90)
        runs+=1
        put(name+".stdout",result.stdout)
        put(name+".stderr",result.stderr)
        ck(result.returncode==code,f"{name} exit {result.returncode}: {result.stdout!r} {result.stderr!r}")
        ck(not result.stderr,f"{name} unexpected diagnostic")
        return result.stdout

    def fields(row,name,**expected):
        h,*pairs=row.split()
        ck(h==name,"unexpected result type: "+row)
        actual=dict(x.split("=",1) for x in pairs)
        ck(len(actual)==len(pairs),"duplicate fields: "+row)
        for key,value in expected.items():
            ck(actual.get(key)==str(value),f"{name} {key}: expected {value}, got {actual.get(key)}")
        return actual

    matrix_a=[(19*i+7*k+3)%31-15 for i in range(4) for k in range(8)]
    matrix_b=[(17*j+11*k+3)%29-14 for j in range(4) for k in range(8)]
    changed=matrix_a[:]
    changed[3]+=9
    initial=bytes(v&255 for v in matrix_a+matrix_b)
    changed_data=bytes(v&255 for v in changed+matrix_b)
    other=bytes((0x30+3*i)&255 for i in range(12))

    def image(name,slot,address,data):
        blob=put(name+".bin",data)
        raw=run(name,"builder",0,"--slot",slot,"--segment",address,blob)
        ck(len(raw)==384,f"{slot} image must be exact")
        return put(name+".payload",raw)

    ia=image("input-a","A","0x230",initial)
    ix=image("input-a-changed","A","0x230",changed_data)
    ib=image("input-b","B","0x500",other)

    def desc(name,*args):
        raw=run(name,"author",0,*args)
        ck(len(raw)==128,"author did not write one descriptor")
        return put(name+".le128",raw)

    da=desc("desc-a","pack","--source","0x230","--shape","64","--extent","64","--element-bits","8","--result-limit","96")
    db=desc("desc-b","pack","--source","0x500","--shape","12","--extent","12","--element-bits","8")
    dx=desc("desc-a-rank2","pack-affine","--source","0x230","--axis","8:8:1","--axis","8:8:8",
            "--element-bits","8","--result-limit","96")

    def expected_tile(values):
        return [sum(values[8*i+k]*matrix_b[8*j+k] for k in range(8))
                for i in range(4) for j in range(4)]

    observ=[]
    for name,ap,values,contents in (("actual",ia,matrix_a,initial),("actual-changed-a",ix,changed,changed_data)):
        lines=run(name,"simulator",0,da,ap,db,ib).decode("ascii").splitlines()
        ck(len(lines)==10,"missing original reports, readbacks, or actual tile")
        fields(lines[0],"SUMMARY",result="complete",device_error=0,completion_b=4,retired=128,live=0)
        for row in (3,4):
            fields(lines[row],"READBACK",slot=0,cta=2*(row-3),bytes=contents.hex())
        for row in (7,8):
            fields(lines[row],"READBACK",slot=1,cta=2*(row-7),bytes=other.hex())
        actual=fields(lines[9],"TENSOR",published=1,ineligible=0,failed=0,snapshot_take=3,snapshot_pay=3,
                      st_take=1,store_mask=255,ld_take=1,array_take=1,paid=1,tag=167,status=0,ld_paid=1,b_held=4)
        ck(0<int(actual["a_paid_cycle"])<int(actual["b_paid_cycle"])<int(actual["first_snapshot_cycle"]),
           "first native snapshot READ did not follow both accepted original terminals")
        words=actual["data"].split(",")
        ck(len(words)==16,"actual compute result missing cells")
        vals=[int(x,16) for x in words]
        signed=[v-(1<<32) if v>>31 else v for v in vals]
        ck(signed==expected_tile(values),f"wrong signed result: {signed}")
        observ.append(signed)
    ck(observ[0][4:]==observ[1][4:] and observ[0][:4]!=observ[1][:4],
       "known single-operand change did not isolate to the first result row")

    for name,desc_a,code,args in (
        ("rank-two-stock-only",dx,0,()),
        ("failed-real-b",da,3,("--model-completion-error","2")),
        ("uncorrectable-source",da,3,("--model-ecc-double","0x240")),
    ):
        lines=run(name,"simulator",code,desc_a,ia,db,ib,*args).decode("ascii").splitlines()
        summary=fields(lines[0],"SUMMARY",result="complete" if code==0 else "rejected")
        tensor=[line for line in lines if line.startswith("TENSOR ")]
        ck(len(tensor)==1,"compound-receipt absence")
        trace=fields(tensor[0],"TENSOR",published=0,ineligible=1,failed=0,snapshot_take=0,snapshot_pay=0,
                     st_take=0,store_mask=0,ld_take=0,array_take=0,paid=0,first_snapshot_cycle=0)
        ck(int(trace["a_paid_cycle"])>0,"control lacked its original A completion")
        fields(lines[1],"INGEST",slot=0,status=0,staged=1)
        if name=="failed-real-b":
            fields(lines[3],"INGEST",slot=1,status=0,staged=1)
        if code:
            ck(summary["lsu_rows"]=="0","failed stock batch exposed an LSU readback")
        if name=="failed-real-b":
            fields(lines[0],"SUMMARY",result="rejected",completion_b=2,device_error=0,staged=128,qualified=128,retired=0,live=3)
            fields(lines[2],"REPORT",slot=0,success=0,b0=0,b1=2,child=1,mask=5,notified=5,
                   status=0,outcome=0,bytes="64,0,64",lease_fault=0)
            ck(not any(line.startswith("REPORT slot=1 ") for line in lines),"slot B should remain staged")
            fields(lines[-1],"FAULT",completion_ordinal=2,paid=1)
            ck(trace["b_held"]=="0" and trace["b_paid_cycle"]=="0","unissued B terminal was credited")
        elif name=="uncorrectable-source":
            fields(lines[0],"SUMMARY",result="rejected",completion_b=4,device_error=0,staged=128,retired=128,live=0)
            fields(lines[2],"REPORT",slot=0,success=0,b0=0,b1=0,child=1,mask=5,notified=5,
                   status=3,outcome=2,bytes="16,0,16",lease_fault=0)
            fields(lines[4],"REPORT",slot=1,success=1,b0=0,b1=0,child=1,mask=5,notified=5,
                   status=0,outcome=0,bytes="12,0,12",lease_fault=0)
            fields(lines[-1],"FAULT",ecc_address="0x240",bits=2,paid=1,corrected=0,guard_error=1)
            ck(trace["b_held"]=="4" and int(trace["a_paid_cycle"])<int(trace["b_paid_cycle"]),
               "uncorrectable control did not pay the real later B")
        else:
            for row,slot,cta,contents in ((3,0,0,initial),(4,0,2,initial),(7,1,0,other),(8,1,2,other)):
                fields(lines[row],"READBACK",slot=slot,cta=cta,bytes=contents.hex())
            ck(trace["b_held"]=="4" and int(trace["a_paid_cycle"])<int(trace["b_paid_cycle"]),
               "rank-two control lacked a real held B before publication denial")

    print(f"PASS p185_dxa_lmem64_tmem_i8 checks={checks} runs={runs}")


if __name__=="__main__":
    main()

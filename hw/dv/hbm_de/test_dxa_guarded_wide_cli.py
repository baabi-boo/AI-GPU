#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Drive separate legacy and wide simulator builds with shared real inputs."""
import argparse
from pathlib import Path
import subprocess


def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for name in ("author","builder","legacy","wide","out"):
        p.add_argument("--"+name,required=True,type=Path)
    a=p.parse_args()
    out=a.out.resolve()
    out.mkdir()
    exe={k:getattr(a,k).resolve(strict=True) for k in ("author","builder","legacy","wide")}
    checks=runs=0

    def ck(good,message):
        nonlocal checks
        if not good:
            raise AssertionError(message)
        checks+=1

    def file(n,data):
        with (out/n).open("xb") as fd:
            fd.write(data)
        return n

    def run(n,tool,rc,*arg):
        nonlocal runs
        r=subprocess.run((exe[tool],*arg),cwd=out,capture_output=True,check=False,timeout=60)
        runs+=1
        file(n+".stdout",r.stdout)
        file(n+".stderr",r.stderr)
        ck(r.returncode==rc,f"{n}: exit {r.returncode}: {r.stderr!r}")
        return r.stdout,r.stderr

    def row(line,kind,**expected):
        item=line.split()
        ck(bool(item) and item[0]==kind,f"missing {kind}: {line}")
        got=dict(x.split("=",1) for x in item[1:])
        ck(len(got)==len(item)-1,f"duplicate fields: {line}")
        for k,want in expected.items():
            ck(got.get(k)==str(want),f"{kind}.{k}: expected {want}, got {got.get(k)}")

    a_bytes=bytes((31+29*i+i//5)&255 for i in range(96))
    period=bytes.fromhex("63d217950b")
    # Raw Snappy: 95 bytes, five literal bytes, COPY_2 of 64 and 26 bytes,
    # each with offset five. The input's last byte is at 0x5ff in slot B.
    snappy=b"\x5f\x10"+period+bytes.fromhex("fe0500660500")
    x=file("plain-a.bin",a_bytes)
    y=file("raw-b.snappy",snappy)
    pa,ea=run("build-a","builder",0,"--slot","A","--segment","0x2f0",x)
    pb,eb=run("build-b","builder",0,"--slot","B","--segment","0x5f3",y)
    ck(not ea and pa==bytes(240)+a_bytes+bytes(48),"exact slot A image")
    ck(not eb and pb==bytes(371)+snappy,"exact slot B image")
    ap=file("a.payload",pa)
    bp=file("b.payload",pb)

    def plain(n,address,size,rc,*extra):
        return run(n,"author",rc,"pack","--source",address,"--shape",str(size),
                   "--extent",str(size),"--element-bits","8",*extra)

    for name,limit in (("default-too-wide",()),("explicit-small",("--result-limit","36")),
                       ("unknown-limit",("--result-limit","97")),
                       ("duplicate-limit",("--result-limit","96","--result-limit","96"))):
        data,err=plain(name,"0x2f0",96,2,*limit)
        ck(not data and bool(err),name+" wrote bytes or omitted diagnostic")
    data,err=plain("wide-one-too-many","0x2f0",97,2,"--result-limit","96")
    ck(not data and b"1 to 96" in err,"author 97 must not publish")
    data,err=plain("wide-a","0x2f0",96,0,"--result-limit","96")
    bad,bad_err=plain("wide-bad-source","0x330",96,0,"--result-limit","96")
    data_b,err_b=run("wide-b","author",0,"pack-snappy","--source","0x5f3",
                     "--extent","95","--element-bits","8","--input-bytes","13","--result-limit","96")
    ck(len(data)==len(bad)==len(data_b)==128 and not (err or bad_err or err_b),"canonical authoring")
    ra,rb,bad_a=file("a.le128",data),file("b.le128",data_b),file("bad-a.le128",bad)
    for name,cap in (("legacy",36),("wide",96)):
        got,err=run(name+"-help",name,0,"--help")
        ck(not err and f"1-{cap} result bytes".encode() in got,name+" advertised wrong limit")

    old,err=run("legacy-denies-wide","legacy",2,ra,ap,rb,bp)
    lines=old.decode("ascii").splitlines()
    ck(not err and len(lines)==1,"legacy must stop before any stock receipt")
    row(lines[0],"SUMMARY",result="malformed-input",cycles=0,meta_write=0,meta_read=0,
        device_read=0,device_write=0,completion_b=0,lsu_rows=0,live=0)

    good,err=run("wide-actual-model","wide",0,ra,ap,rb,bp)
    lines=good.decode("ascii").splitlines()
    ck(not err and len(lines)==9,"wide model did not yield both complete reports")
    row(lines[0],"SUMMARY",result="complete",meta_write=4,meta_read=4,device_write=4,
        completion_b=4,lsu_rows=16,device_error=0,staged=128,qualified=128,retired=128,live=0)
    ck(int(dict(x.split("=",1) for x in lines[0].split()[1:])["device_read"])>4,
       "real device demand reads did not accompany descriptor reads")
    for slot,expected in enumerate((a_bytes,period*19)):
        i=1+4*slot
        row(lines[i],"INGEST",slot=slot,status=0,beats=2,staged=1)
        row(lines[i+1],"REPORT",slot=slot,success=1,b0=0,b1=0,mask=5,notified=5,
            bytes=f"{len(expected)},0,{len(expected)}")
        for offs,cta in ((2,0),(3,2)):
            row(lines[i+offs],"READBACK",slot=slot,cta=cta,bytes=expected.hex())

    bad,err=run("wide-guard-still-owns-source","wide",3,bad_a,ap,rb,bp)
    # The bad A address belongs to slot A and crosses its end. Submit it
    # first so no conditionally successful older job can touch device/LMEM.
    lines=bad.decode("ascii").splitlines()
    ck(not err and len(lines)==2,"bad first job must block the batch")
    row(lines[0],"SUMMARY",result="rejected",device_read=0,device_write=0,
        completion_b=0,lsu_rows=0,staged=0,qualified=0,retired=0,live=0)
    row(lines[1],"INGEST",slot=0,status=4,beats=2,staged=0)
    print(f"PASS p181_dxa_wide_model checks={checks} runs={runs}")


if __name__=="__main__":
    main()

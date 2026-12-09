#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify standalone image assembly and optional genuine stock-modeled readback."""
import argparse
from pathlib import Path
import subprocess


class Proof:
    def __init__(self,args):
        self.builder=args.builder.resolve(strict=True)
        self.author=args.author.resolve(strict=True) if args.author else None
        self.sim=args.simulator.resolve(strict=True) if args.simulator else None
        self.out=args.out.resolve(); self.out.mkdir()
        self.checks=0;self.runs=0

    def check(self,condition,why):
        if not condition:
            raise AssertionError(why)
        self.checks+=1

    def put(self,name,data):
        file=self.out/name
        with file.open("xb") as f:f.write(data)
        return file

    def run(self,name,exe,code,*args):
        data=subprocess.run((exe,*args),cwd=self.out,capture_output=True,timeout=60,check=False)
        self.runs+=1
        self.put(name+".stdout",data.stdout)
        self.put(name+".stderr",data.stderr)
        self.check(data.returncode==code,f"{name} exit {data.returncode}: {data.stderr!r}")
        self.check((not data.stderr) if code==0 else bool(data.stderr),f"{name} stderr contract")
        return data.stdout

    def row(self,line,label,**values):
        items=line.split()
        self.check(bool(items) and items[0]==label,f"{label} missing: {line}")
        fields=dict(s.split("=",1) for s in items[1:])
        self.check(len(fields)==len(items)-1,f"duplicate field: {line}")
        for field,want in values.items():
            self.check(fields.get(field)==str(want),f"{label}.{field}: expected {want}, got {fields.get(field)}")


def test_host(t):
    first=bytes.fromhex("11 22 33 44")
    second=bytes.fromhex("aa bb cc dd")
    raw_b=bytes.fromhex("24 10 63 d2 17 95 0b 7a 05 00")
    x=t.put("first.bin",first).name;y=t.put("second.bin",second).name
    z=t.put("snappy.bin",raw_b).name
    empty=t.put("empty.bin",b"").name
    edge=t.put("last-byte.bin",b"\xa5").name
    big=t.put("385.bin",bytes(385)).name

    # A segments form eight adjacent bytes and are deliberately supplied
    # in reverse order. Disjoint segment order must not affect the image.
    a=t.run("assembly-a",t.builder,0,"--slot","A","--fill-byte","0x6d",
            "--segment","0x241",y,"--segment","0x23d",x)
    expected_a=bytearray([0x6d]*384)
    expected_a[0x3d:0x45]=first+second
    t.check(a==expected_a,"A fill or adjacent segments differ byte-for-byte")
    ap=t.put("a.payload",a)
    b=t.run("assembly-b",t.builder,0,"--segment","1526",z,"--slot","B")
    expected_b=bytearray(384); expected_b[-10:]=raw_b
    t.check(b==expected_b,"B exact upper edge / default fill")
    bp=t.put("b.payload",b)
    last=t.run("exact-last-byte",t.builder,0,"--slot","B","--segment","0x5ff",edge)
    t.check(last==bytes(383)+b"\xa5","1-byte final segment must fit exactly")
    wrong={
        "overlapping-segments":("--slot","A","--segment","0x23d",x,"--segment","0x23f",y),
        "segment-before-window":("--slot","A","--segment","0x1ff",x),
        "segment-at-exclusive-end":("--slot","B","--segment","0x600",edge),
        "segment-over-end":("--slot","B","--segment","0x5ff",x),
        "whole-window-too-large":("--slot","A","--segment","0x200",big),
        "empty-segment":("--slot","A","--segment","0x200",empty),
        "bad-fill":("--slot","A","--fill-byte","256","--segment","0x200",x),
        "duplicate-slot":("--slot","A","--slot","B","--segment","0x480",edge),
        "missing-segment":("--slot","A"),
    }
    for name,args in wrong.items():
        t.check(not t.run(name,t.builder,2,*args),f"{name} leaked image bytes")
    return ap,bp,bytes(expected_a[0x39:0x45]),(bytes.fromhex("63d217950b")*8)[:36]


def test_sim(t,ap,bp,a_expected,b_expected):
    a=t.run("author-plain-a",t.author,0,"pack","--source","0x239",
            "--shape","3","--extent","3","--element-bits","32")
    b=t.run("author-snappy-b",t.author,0,"pack-snappy","--source","0x5f6",
            "--extent","9","--element-bits","32","--input-bytes","10")
    t.check(len(a)==len(b)==128,"author output must contain exactly one record per slot")
    ra=t.put("a.le128",a); rb=t.put("b.le128",b)
    text=t.run("model-images",t.sim,0,ra.name,ap.name,rb.name,bp.name).decode("ascii").splitlines()
    t.check(len(text)==9,"actual model omitted a report or CTA result")
    t.row(text[0],"SUMMARY",result="complete",completion_b=4,lsu_rows=8,
          staged=128,qualified=128,retired=128,live=0)
    for slot,want in enumerate((a_expected,b_expected)):
        i=1+4*slot
        t.row(text[i],"INGEST",slot=slot,status=0,staged=1)
        t.row(text[i+1],"REPORT",slot=slot,success=1,b0=0,b1=0,mask=5,notified=5,bytes=f"{len(want)},0,{len(want)}")
        for j,cta in ((2,0),(3,2)):
            t.row(text[i+j],"READBACK",slot=slot,cta=cta,bytes=want.hex())


def main():
    parser=argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--builder",type=Path,required=True)
    parser.add_argument("--author",type=Path)
    parser.add_argument("--simulator",type=Path)
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    if (args.author is None)!=(args.simulator is None):
        parser.error("both --author and --simulator are required together")
    t=Proof(args)
    pair=test_host(t)
    if t.sim:
        test_sim(t,*pair)
    print(f"PASS p180_dxa_payload_image mode={'roundtrip' if t.sim else 'host'} checks={t.checks} runs={t.runs}")


if __name__=="__main__":
    main()

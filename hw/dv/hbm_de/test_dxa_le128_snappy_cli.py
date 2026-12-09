#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Author compressed records using the real host program, then run stock Snappy."""
import argparse
from pathlib import Path
import subprocess


class Check:
    def __init__(self, args):
        self.tool=args.tool.resolve(strict=True)
        self.sim=args.simulator.resolve(strict=True)
        self.out=args.out.resolve()
        self.out.mkdir()
        self.checks=0
        self.processes=0

    def verify(self, condition, failure):
        if not condition:
            raise AssertionError(failure)
        self.checks+=1

    def put(self, name, value):
        path=self.out/name
        with path.open("xb") as f:
            f.write(value)
        return path

    def run(self, name, exe, status, *params):
        event=subprocess.run((exe,*params),check=False,capture_output=True,timeout=60)
        self.put(name+".stdout",event.stdout)
        self.put(name+".stderr",event.stderr)
        self.processes+=1
        self.verify(event.returncode==status,f"{name} unexpected exit {event.returncode}: {event.stdout!r} {event.stderr!r}")
        if status!=2:
            self.verify(not event.stderr,f"{name} output error: {event.stderr!r}")
        return event

    def pack(self, name, *, source, elem, extent, input_length):
        event=self.run(name,self.tool,0,"pack-snappy","--source",hex(source),
                       "--element-bits",str(8*elem),"--extent",str(extent),"--input-bytes",str(input_length))
        raw=event.stdout
        self.verify(len(raw)==128,f"{name} record length")
        self.verify(raw[:8]==b"DXA2"+bytes((1,1,elem.bit_length()-1,0x18)),f"{name} header")
        for start,end,value in ((8,16,source),(26,28,extent),(94,98,elem*extent),(98,102,input_length)):
            self.verify(int.from_bytes(raw[start:end],"little")==value,f"{name} field [{start}:{end}]")
        for a,b in ((16,26),(28,94),(102,128)):
            self.verify(not any(raw[a:b]),f"{name} inactive or affine fields must be zero")
        return self.put(name+".le128",raw)

    def row(self, line, label, **want):
        parts=line.split()
        self.verify(bool(parts) and parts[0]==label,f"{label} missing from {line}")
        fields=dict(v.split("=",1) for v in parts[1:])
        self.verify(len(parts)-1==len(fields),f"duplicate field in {line}")
        for name,value in want.items():
            self.verify(fields.get(name)==str(value),f"{label}.{name}: wanted {value}, got {fields.get(name)}")


def main():
    parser=argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--tool",type=Path,required=True)
    parser.add_argument("--simulator",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    c=Check(parser.parse_args())
    # Host tool emits only the descriptor, not these independently supplied raw blocks.
    block_a=bytes.fromhex("18 0c 91 2b 37 e4 4e 04 00")
    block_b=bytes.fromhex("24 10 63 d2 17 95 0b 7a 05 00")
    a=c.pack("a",source=0x23f,elem=2,extent=12,input_length=len(block_a))
    b=c.pack("b",source=0x5f6,elem=4,extent=9,input_length=len(block_b))
    oversized=c.pack("outside",source=0x480,elem=4,extent=9,input_length=385)
    output=c.run("inspect-snappy",c.tool,0,"inspect",a).stdout.decode("ascii").splitlines()
    for field in ("format=le128","rank=1","element_bits=16","source=0x23f","expected_bytes=24",
                  "compressed=yes","input_bytes=9","axis[0] shape=0 extent=12 origin=0 stride=0"):
        c.verify(output.count(field)==1,f"inspect missing {field}")
    required=("--source","0x200","--element-bits","8","--extent","24")
    invalid={
        "missing-input":required,
        "repeated-input":(*required,"--input-bytes","9","--input-bytes","9"),
        "zero-input":(*required,"--input-bytes","0"),
        "not-a-wire-length":(*required,"--input-bytes","4294967296"),
        "ambiguous-affine-input":(*required,"--input-bytes","9","--stride","1"),
    }
    for name,arguments in invalid.items():
        event=c.run(name,c.tool,2,"pack-snappy",*arguments)
        c.verify(not event.stdout and bool(event.stderr),f"{name} exposed output")

    def image(block, offset, salt):
        data=bytearray((31*i+salt)&255 for i in range(384))
        data[offset:offset+len(block)]=block
        return data

    pa=c.put("a.payload",image(block_a,63,29))
    pb=c.put("b.payload",image(block_b,374,61))
    wrong=bytearray(block_b); wrong[-2]=0
    faulty=c.put("b-wrong.payload",image(wrong,374,61))
    good=c.run("authored-records",c.sim,0,a,pa,b,pb).stdout.decode("ascii").splitlines()
    c.verify(len(good)==9,"missing completed typed results")
    c.row(good[0],"SUMMARY",result="complete",completion_b=4,lsu_rows=8)
    expected_a=bytes.fromhex("91 2b 37 e4")*6
    expected_b=(bytes.fromhex("63 d2 17 95 0b")*8)[:36]
    for slot,data in enumerate((expected_a,expected_b)):
        at=1+4*slot
        c.row(good[at],"INGEST",slot=slot,status=0,staged=1)
        c.row(good[at+1],"REPORT",slot=slot,success=1,mask=5,notified=5,b0=0,b1=0,
              bytes=f"{len(data)},0,{len(data)}")
        for at_cta,cta in ((2,0),(3,2)):
            c.row(good[at+at_cta],"READBACK",slot=slot,cta=cta,bytes=data.hex())
    codec=c.run("authored-record-bad-copy",c.sim,3,a,pa,b,faulty).stdout.decode("ascii").splitlines()
    c.verify(len(codec)==5,"failed codec exposure")
    c.row(codec[0],"SUMMARY",result="rejected",completion_b=4,lsu_rows=0)
    c.row(codec[2],"REPORT",slot=0,success=1,bytes="24,0,24")
    c.row(codec[4],"REPORT",slot=1,success=0,status=5,codec=3,bytes="4,0,4")
    denied=c.run("authored-stock-denial",c.sim,3,a,pa,oversized,pb).stdout.decode("ascii").splitlines()
    c.verify(len(denied)==3,"denied stock span exposed a completion or readback")
    c.row(denied[0],"SUMMARY",result="rejected",meta_read=4,device_read=0,device_write=0,
          completion_b=0,lsu_rows=0,staged=64,qualified=0,retired=0,live=1)
    c.row(denied[2],"INGEST",slot=1,status=4,beats=2,staged=0)
    print(f"PASS p174_le128_snappy_tool checks={c.checks} runs={c.processes}")


if __name__=="__main__":
    main()

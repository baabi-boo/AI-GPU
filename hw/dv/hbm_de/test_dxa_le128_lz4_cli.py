#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Use actual record authoring and stock RTL for bounded raw LZ4 blocks."""
import argparse
from pathlib import Path
import runpy


def main():
    parser=argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--tool",type=Path,required=True)
    parser.add_argument("--simulator",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    # Common process archive/assertion machinery; never call the Snappy test main.
    prior=Path(__file__).with_name("test_dxa_le128_snappy_cli.py")
    check=runpy.run_path(str(prior))["Check"](parser.parse_args())

    raw_a=bytes.fromhex("3c 91 2b 37 02 00 50 e4 45 c6 71 0a")
    raw_b=bytes.fromhex("5f 63 d2 17 95 0b 03 00 07 50 48 a3 6d 21 fe")
    expected_a=bytes.fromhex("912b372b372b372b372b372b372b372b372b37e445c6710a")
    expected_b=bytes.fromhex("63d217950b17950b17950b17950b17950b17950b17950b17950b17950b179548a36d21fe")
    def pack(name,source,extent,elem,len_input,codec=0):
        command="pack-lz4" if codec==0 else "pack-snappy"
        blob=check.run(name,check.tool,0,command,"--source",hex(source),"--extent",str(extent),
                       "--element-bits",str(8*elem),"--input-bytes",str(len_input)).stdout
        check.verify(len(blob)==128,"canonical record length")
        check.verify(blob[:8]==b"DXA2"+bytes((1,1,elem.bit_length()-1,0x08|codec<<4)),f"{name} canonical flags")
        for a,b,w in ((8,16,source),(26,28,extent),(94,98,extent*elem),(98,102,len_input)):
            check.verify(int.from_bytes(blob[a:b],"little")==w,f"{name} field[{a}:{b}]")
        for a,b in ((16,26),(28,94),(102,128)):
            check.verify(not any(blob[a:b]),f"{name} inactive geometry")
        return check.put(name+".le128",blob)

    def image(name,offset,block,filler):
        data=bytearray((19*i+filler)&255 for i in range(384))
        assert 0<=offset<=len(data)-len(block)
        data[offset:offset+len(block)]=block
        return check.put(name+".payload",data)

    a=pack("a-lz4",0x23c,12,2,12)
    b=pack("b-lz4",0x5f1,9,4,15)
    mismatch=pack("b-wrong-mode",0x5f1,9,4,15,codec=1)
    span=pack("b-outside",0x5f2,9,4,15)
    pa=image("a",60,raw_a,13)
    pb=image("b",369,raw_b,79)
    damaged=bytearray(raw_b);damaged[9]=0x40
    damaged_file=image("b-truncated-offset",369,damaged,79)
    s=check.run("inspect-lz4",check.tool,0,"inspect",b).stdout.decode("ascii").splitlines()
    for word in ("rank=1","element_bits=32","compressed=yes","source=0x5f1","expected_bytes=36","input_bytes=15"):
        check.verify(s.count(word)==1,f"inspect failed to render {word}")
    wrong=check.run("missing-lz4-length",check.tool,2,"pack-lz4","--source","0x200","--extent","9","--element-bits","32")
    check.verify(not wrong.stdout and bool(wrong.stderr),"bad pack cannot emit a record")
    def sim(name,exit_status,desc,media):
        return check.run(name,check.sim,exit_status,a,pa,desc,media).stdout.decode("ascii").splitlines()
    good=sim("lz4-complete",0,b,pb)
    check.verify(len(good)==9,"missing actual modeled reports/readbacks")
    check.row(good[0],"SUMMARY",result="complete",meta_read=4,completion_b=4,lsu_rows=8,staged=128,qualified=128,retired=128)
    for slot,want in enumerate((expected_a,expected_b)):
        at=1+4*slot
        check.row(good[at],"INGEST",slot=slot,status=0,staged=1)
        check.row(good[at+1],"REPORT",slot=slot,success=1,b0=0,b1=0,mask=5,notified=5,bytes=f"{len(want)},0,{len(want)}")
        for i,cta in ((2,0),(3,2)):
            check.row(good[at+i],"READBACK",slot=slot,cta=cta,bytes=want.hex())
    for name,desc,media,status,count in (("lz4-bad-tail",b,damaged_file,1,"32,0,32"),
                                          ("wrong-codec",mismatch,pb,2,"0,0,0")):
        out=sim(name,3,desc,media)
        check.verify(len(out)==5,"failed batch must not expose LSU data")
        check.row(out[0],"SUMMARY",result="rejected",completion_b=4,lsu_rows=0,retired=128)
        check.row(out[2],"REPORT",slot=0,success=1,bytes="24,0,24")
        check.row(out[4],"REPORT",slot=1,success=0,b0=0,b1=0,outcome=2,status=5,codec=status,bytes=count)
    out=sim("lz4-stock-span",3,span,pb)
    check.verify(len(out)==3,"ingress denial escaped to completion")
    check.row(out[0],"SUMMARY",result="rejected",meta_read=4,device_read=0,device_write=0,
              completion_b=0,lsu_rows=0,staged=64,qualified=0,retired=0,live=1)
    check.row(out[2],"INGEST",slot=1,status=4,beats=2,staged=0)
    print(f"PASS p175_le128_lz4_tool checks={check.checks} runs={check.processes}")


if __name__=="__main__":
    main()

#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Author raw DEFLATE descriptors and verify genuine stock-modeled outcomes."""
import argparse
from pathlib import Path
import runpy


def main():
    parser=argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--tool",type=Path,required=True)
    parser.add_argument("--simulator",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    common=Path(__file__).with_name("test_dxa_le128_snappy_cli.py")
    c=runpy.run_path(str(common))["Check"](parser.parse_args())
    # A uses fixed Huffman and a history copy. B has two stored blocks.
    a_raw=bytes.fromhex("9ba88d09cd9fb81e0300")
    a_data=bytes.fromhex("912b912b912b912b912b912b912b912b912b912b37e445c6")
    b_raw=bytes.fromhex("000900f6ff63d217950b48a36d21011b00e4fffe001a0d0a3f61e8049952b0a7866c714237fa59125580cac3e10a")
    b_data=bytes.fromhex("63d217950b48a36d21fe001a0d0a3f61e8049952b0a7866c714237fa59125580cac3e10a")
    # An actual zlib-wrapped stream with the same decoded B value.
    wrapped=bytes.fromhex("7801012400dbff63d217950b48a36d21fe001a0d0a3f61e8049952b0a7866c714237fa59125580cac3e10a015c0ef1")

    def pack(name,source,width,extent,length):
        r=c.run(name,c.tool,0,"pack-deflate","--source",hex(source),"--element-bits",str(width*8),
                "--extent",str(extent),"--input-bytes",str(length)).stdout
        c.verify(len(r)==128,f"{name} not exactly one LE128 record")
        c.verify(r[:8]==b"DXA2"+bytes((1,1,width.bit_length()-1,0x28)),f"{name} wrong raw codec flags")
        for lo,hi,value in ((8,16,source),(26,28,extent),(94,98,width*extent),(98,102,length)):
            c.verify(int.from_bytes(r[lo:hi],"little")==value,f"{name} field[{lo}:{hi}]")
        for lo,hi in ((16,26),(28,94),(102,128)):
            c.verify(not any(r[lo:hi]),f"{name} inactive and affine bytes must be zero")
        return c.put(name+".le128",r)

    def image(name,offset,raw,salt):
        data=bytearray((31*i+salt)&255 for i in range(384))
        assert 0<=offset<=len(data)-len(raw)
        data[offset:offset+len(raw)]=raw
        return c.put(name+".payload",data)

    a_src=0x23e; b_src=0x600-len(b_raw)
    a=pack("a-deflate",a_src,2,12,len(a_raw))
    b=pack("b-deflate",b_src,4,9,len(b_raw))
    beyond=pack("b-outside",b_src+1,4,9,len(b_raw))
    shortened=pack("b-truncated",b_src,4,9,len(b_raw)-1)
    wrapper=pack("b-zlib-wrapper",0x510,4,9,len(wrapped))
    pa=image("a",a_src-0x200,a_raw,17)
    pb=image("b",b_src-0x480,b_raw,61)
    wp=image("b-zlib",0x510-0x480,wrapped,61)
    invalid=bytearray(b_raw);invalid[17]^=1
    ip=image("b-bad-length",b_src-0x480,invalid,61)

    inspected=c.run("inspect-deflate",c.tool,0,"inspect",b).stdout.decode("ascii").splitlines()
    for word in ("rank=1","element_bits=32","compressed=yes","source=0x5d2","expected_bytes=36","input_bytes=46"):
        c.verify(inspected.count(word)==1,f"missing inspect field {word}")
    error=c.run("missing-input-bytes",c.tool,2,"pack-deflate","--source","0x200","--extent","9","--element-bits","32")
    c.verify(not error.stdout and bool(error.stderr),"invalid authoring unexpectedly wrote bytes")

    def sim(name,code,desc,media):
        return c.run(name,c.sim,code,a,pa,desc,media).stdout.decode("ascii").splitlines()
    good=sim("deflate-complete",0,b,pb)
    c.verify(len(good)==9,"expected two actual ingests, reports and both CTA pairs")
    c.row(good[0],"SUMMARY",result="complete",meta_read=4,completion_b=4,lsu_rows=8,staged=128,qualified=128,retired=128)
    for slot,want in enumerate((a_data,b_data)):
        at=1+slot*4
        c.row(good[at],"INGEST",slot=slot,status=0,staged=1)
        c.row(good[at+1],"REPORT",slot=slot,success=1,b0=0,b1=0,mask=5,notified=5,bytes=f"{len(want)},0,{len(want)}")
        for i,cta in ((2,0),(3,2)):
            c.row(good[at+i],"READBACK",slot=slot,cta=cta,bytes=want.hex())

    for name,desc,media,prefix in (("bad-second-block-length",b,ip,8),("zlib-not-raw",wrapper,wp,0),
                                    ("truncated-b",shortened,pb,32)):
        out=sim(name,3,desc,media)
        c.verify(len(out)==5,"codec failure exposed an LSU dump")
        c.row(out[0],"SUMMARY",result="rejected",completion_b=4,lsu_rows=0,retired=128)
        c.row(out[2],"REPORT",slot=0,success=1,bytes="24,0,24")
        c.row(out[4],"REPORT",slot=1,success=0,b0=0,b1=0,outcome=2,status=5,codec=1,bytes=f"{prefix},0,{prefix}")

    out=sim("deflate-stock-span",3,beyond,pb)
    c.verify(len(out)==3,"source-span denial escaped to dispatch")
    c.row(out[0],"SUMMARY",result="rejected",meta_read=4,device_read=0,device_write=0,completion_b=0,
          lsu_rows=0,staged=64,qualified=0,retired=0,live=1)
    c.row(out[2],"INGEST",slot=1,status=4,beats=2,staged=0)
    print(f"PASS p176_le128_deflate_tool checks={c.checks} runs={c.processes}")


if __name__=="__main__":
    main()

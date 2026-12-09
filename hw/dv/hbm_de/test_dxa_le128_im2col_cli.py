#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Use the host im2col authoring command and the real stock tensor mapper."""
import argparse
from dataclasses import dataclass, replace
from itertools import product
from pathlib import Path
import runpy


@dataclass(frozen=True)
class ImageTile:
    source: int
    width: int
    shape: tuple
    extent: tuple
    stride: tuple
    origin: tuple
    batch: int
    step: tuple
    dilation: tuple
    pad: tuple
    fill: int

    def readout(self, base, image):
        vals=[]
        for rev in product(*(range(n) for n in reversed(self.extent))):
            c,ox,oy,kx,ky=(i+v for i,v in zip(reversed(rev),self.origin,strict=True))
            x=ox*self.step[0]+kx*self.dilation[0]-self.pad[0]
            y=oy*self.step[1]+ky*self.dilation[1]-self.pad[1]
            physical=(c,x,y,self.batch)
            if any(not 0<=v<n for v,n in zip(physical,self.shape[:4],strict=True)):
                vals.append(self.fill.to_bytes(8,"little")[:self.width])
            else:
                addr=self.source-base+sum(i*s for i,s in zip(physical,self.stride[:4],strict=True))
                assert 0<=addr<=len(image)-self.width
                vals.append(image[addr:addr+self.width])
        return b"".join(vals)


def main():
    parser=argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--tool",type=Path,required=True)
    parser.add_argument("--simulator",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    common=Path(__file__).with_name("test_dxa_le128_snappy_cli.py")
    c=runpy.run_path(str(common))["Check"](parser.parse_args())
    a=ImageTile(0x218,1,(2,4,5,2,0),(2,2,2,2,2),(1,3,13,71,0),(0,1,0,-1,0),1,(2,3),(1,2),(2,1),0xe7)
    b=ImageTile(0x523,2,(2,4,4,2,0),(2,3,1,1,3),(3,7,28,111,0),(0,0,1,1,-1),0,(2,1),(1,2),(1,0),0xab95)
    a0=replace(a,batch=0)
    overflow=replace(b,source=0x524)
    img_a=bytes((29*i+0x31)&255 for i in range(384))
    img_b=bytes((37*i+0x17)&255 for i in range(384))
    payload_a=c.put("a.payload",img_a);payload_b=c.put("b.payload",img_b)

    def pack(name,d):
        args=["pack-im2col","--source",hex(d.source),"--element-bits",str(d.width*8),"--batch",str(d.batch),
              "--step",":".join(map(str,d.step)),"--dilation",":".join(map(str,d.dilation)),
              "--pad",":".join(map(str,d.pad)),"--fill",hex(d.fill)]
        fields=[(8,16,d.source,False),(86,94,d.fill,False)]
        size=d.width
        for i,(shape,extent,stride,origin) in enumerate(zip(d.shape,d.extent,d.stride,d.origin,strict=True)):
            args.extend(("--axis",f"{shape}:{extent}:{stride}:{origin}"))
            size*=extent
            for at,n,v,signed in ((16,2,shape,False),(26,2,extent,False),
                                   (36,4,origin,True),(56,6,stride,False)):
                fields.append((at+i*n,at+(i+1)*n,v,signed))
        fields.append((94,98,size,False))
        for i,v in enumerate((d.batch,*d.step,*d.dilation,*d.pad),start=51):
            fields.append((i*2,(i+1)*2,v,False))
        raw=c.run(name,c.tool,0,*args).stdout
        c.verify(len(raw)==128 and raw[:8]==b"DXA2"+bytes((1,5,d.width.bit_length()-1,4)),f"{name} canonical header")
        for lo,hi,w,signed in fields:
            c.verify(int.from_bytes(raw[lo:hi],"little",signed=signed)==w,f"{name} field [{lo}:{hi}]")
        c.verify(not any(raw[98:102]) and not any(raw[116:]),f"{name} compression/reserved data")
        return c.put(name+".le128",raw),raw

    ra,_=pack("a-im2col",a)
    rb,raw_b=pack("b-im2col",b)
    rz,_=pack("a-batch-zero",a0)
    ro,_=pack("b-full-shape-over",overflow)
    # Structural LE128 permits this in-width dummy field, but the standalone
    # author's profile deliberately requires the absent physical axis to be zero.
    d=bytearray(raw_b);d[24]=1
    bad_dummy=c.put("b-nonzero-dummy.le128",d)
    text=c.run("inspect-im2col",c.tool,0,"inspect",rb).stdout.decode("ascii").splitlines()
    for field in ("rank=5","im2col=yes","compressed=no","expected_bytes=36","axis[4] shape=0 extent=3 origin=-1 stride=0"):
        c.verify(text.count(field)==1,f"missing {field}")
    fields=("--source","0x200","--element-bits","8","--batch","0","--step","0:1","--dilation","1:1",
            "--axis","1:1:1","--axis","1:1:2","--axis","1:1:3","--axis","1:1:4","--axis","0:1:0")
    rejected=c.run("zero-step-authoring",c.tool,2,"pack-im2col",*fields)
    c.verify(not rejected.stdout and bool(rejected.stderr),"zero step wrote a record")

    got=[]
    for name,ar,tile in (("im2col-both",ra,a),("im2col-change-batch",rz,a0)):
        rx=c.run(name,c.sim,0,ar,payload_a,rb,payload_b).stdout.decode("ascii").splitlines()
        c.verify(len(rx)==9,"complete im2col lacks real reports or CTA pairs")
        c.row(rx[0],"SUMMARY",result="complete",completion_b=4,lsu_rows=8,staged=128,qualified=128,retired=128)
        left=tile.readout(0x200,img_a);right=b.readout(0x480,img_b)
        got.append(left)
        for slot,want in enumerate((left,right)):
            i=1+4*slot
            c.row(rx[i],"INGEST",slot=slot,status=0,staged=1)
            c.row(rx[i+1],"REPORT",slot=slot,success=1,b0=0,b1=0,mask=5,notified=5,bytes=f"{len(want)},0,{len(want)}")
            for j,cta in ((2,0),(3,2)):
                c.row(rx[i+j],"READBACK",slot=slot,cta=cta,bytes=want.hex())
    c.verify(got[0]!=got[1],"reference batch variation failed to change data")

    reject=c.run("stock-full-image-span",c.sim,3,ra,payload_a,ro,payload_b).stdout.decode("ascii").splitlines()
    c.verify(len(reject)==3,"source denial escaped to completion")
    c.row(reject[0],"SUMMARY",result="rejected",meta_read=4,device_read=0,device_write=0,completion_b=0,
          lsu_rows=0,staged=64,qualified=0,retired=0,live=1)
    c.row(reject[2],"INGEST",slot=1,status=4,beats=2,staged=0)
    old=c.run("profile-dummy-axis",c.sim,2,ra,payload_a,bad_dummy,payload_b).stdout.decode("ascii").splitlines()
    c.verify(len(old)==1,"unsupported physical dummy reached RTL")
    c.row(old[0],"SUMMARY",result="malformed-input",cycles=0,meta_read=0,device_read=0,completion_b=0,lsu_rows=0)
    print(f"PASS p179_le128_im2col_tool checks={c.checks} runs={c.processes}")


if __name__=="__main__":
    main()

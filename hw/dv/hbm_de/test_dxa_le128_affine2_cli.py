#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify rank-two descriptor authoring and actual stock affine readback."""
import argparse
from dataclasses import dataclass
from pathlib import Path
import runpy


@dataclass(frozen=True)
class Axis:
    shape: int
    extent: int
    stride: int
    origin: int = 0


@dataclass(frozen=True)
class Tile:
    source: int
    width: int
    axes: tuple[Axis, Axis]
    fill: int

    def result(self, base, data):
        inner,outer=self.axes
        rows=[]
        for y in range(outer.origin,outer.origin+outer.extent):
            for x in range(inner.origin,inner.origin+inner.extent):
                if not (0<=x<inner.shape and 0<=y<outer.shape):
                    rows.append(self.fill.to_bytes(8,"little")[:self.width])
                    continue
                start=self.source-base+x*inner.stride+y*outer.stride
                assert 0<=start<=len(data)-self.width
                rows.append(data[start:start+self.width])
        return b"".join(rows)

    def args(self):
        flags=["--source",hex(self.source),"--element-bits",str(self.width*8),"--fill",hex(self.fill)]
        for i,a in enumerate(self.axes):
            flags.extend((f"--shape{i}",str(a.shape),f"--extent{i}",str(a.extent),
                          f"--stride{i}",str(a.stride),f"--origin{i}",str(a.origin)))
        return flags


def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("--tool",type=Path,required=True)
    p.add_argument("--simulator",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    common=Path(__file__).with_name("test_dxa_le128_snappy_cli.py")
    c=runpy.run_path(str(common))["Check"](p.parse_args())
    a=Tile(0x22a,2,(Axis(3,4,3,-1),Axis(3,3,21,1)),0x1122334455669bde)
    b=Tile(0x597,4,(Axis(3,3,7,1),Axis(4,3,29,-1)),0x8899aabbcc5a7d03)
    small=Tile(0x230,1,(Axis(5,3,2,-1),Axis(3,2,16,1)),0xd5)
    # This entire physical tensor exceeds the aperture by one byte although all
    # coordinates selected by its output tile remain within the input image.
    over=Tile(b.source+1,b.width,b.axes,b.fill)

    def pack(name,d):
        raw=c.run(name,c.tool,0,"pack-affine2",*d.args()).stdout
        c.verify(len(raw)==128,f"{name} wire size")
        c.verify(raw[:8]==b"DXA2"+bytes((1,2,d.width.bit_length()-1,0)),f"{name} rank and flags")
        fields=[(8,16,d.source,False),(86,94,d.fill,False),
                (94,98,d.width*d.axes[0].extent*d.axes[1].extent,False)]
        for i,a in enumerate(d.axes):
            fields.extend(((16+2*i,18+2*i,a.shape,False),(26+2*i,28+2*i,a.extent,False),
                           (36+4*i,40+4*i,a.origin,True),(56+6*i,62+6*i,a.stride,False)))
        for lo,hi,v,signed in fields:
            c.verify(int.from_bytes(raw[lo:hi],"little",signed=signed)==v,f"{name} field[{lo}:{hi}]")
        c.verify(all(not any(raw[lo:hi]) for lo,hi in ((20,26),(30,36),(44,56),(68,86),(98,128))),
                 f"{name} inactive options")
        return c.put(name+".le128",raw),raw

    a_record,_=pack("a-affine2",a)
    b_record,b_wire=pack("b-affine2",b)
    over_record,_=pack("b-shape-outside",over)
    small_record,_=pack("a-small",small)
    left=bytearray((23*i+31)&255 for i in range(384))
    right=bytearray((41*i+7)&255 for i in range(384))
    for image,values in ((left,{63:"7131",66:"96e0",69:"4bff",84:"c260",87:"872d",90:"15b8"}),
                         (right,{286:"89170cdd",293:"34ce9210",315:"fe227ba5",322:"815ec327"})):
        for offset,text in values.items():
            raw=bytes.fromhex(text); image[offset:offset+len(raw)]=raw
    a_image=c.put("a.payload",left)
    b_image=c.put("b.payload",right)
    # Also reuse the plain v1 command in a mixed valid batch.
    one=c.run("b-plain",c.tool,0,"pack","--source","0x480","--element-bits","32","--shape","1","--extent","1").stdout
    c.verify(len(one)==128,"plain compatibility record")
    plain=c.put("b-plain.le128",one)
    inspected=c.run("inspect-affine2",c.tool,0,"inspect",b_record).stdout.decode("ascii").splitlines()
    for field in ("rank=2","source=0x597","expected_bytes=36","axis[0] shape=3 extent=3 origin=1 stride=7",
                  "axis[1] shape=4 extent=3 origin=-1 stride=29"):
        c.verify(inspected.count(field)==1,f"inspect did not show {field}")

    # Only bits that select the compressed codec and input count change.
    # Rank-two compressed descriptors are canonical but outside this profile.
    compressed=bytearray(b_wire);compressed[7]=0x18;compressed[98:102]=(6).to_bytes(4,"little")
    unsupported=c.put("b-compressed-rank2.le128",compressed)
    invalid=c.run("bad-scalar-options",c.tool,2,"pack-affine2",*a.args(),"--shape","3")
    c.verify(not invalid.stdout and bool(invalid.stderr),"plain-only flag must not write output")

    cases=(("two-affine2",a_record,b_record,(a.result(0x200,left),b.result(0x480,right))),
           ("mixed-rank",small_record,plain,(small.result(0x200,left),bytes(right[:4]))))
    for name,aa,bb,values in cases:
        lines=c.run(name,c.sim,0,aa,a_image,bb,b_image).stdout.decode("ascii").splitlines()
        c.verify(len(lines)==9,"incomplete typed reports or readback")
        rows=sum(4 if len(v)>4 else 2 for v in values)
        c.row(lines[0],"SUMMARY",result="complete",completion_b=4,lsu_rows=rows,
              staged=128,qualified=128,retired=128,live=0)
        for slot,value in enumerate(values):
            at=1+4*slot
            c.row(lines[at],"INGEST",slot=slot,status=0,beats=2,staged=1)
            c.row(lines[at+1],"REPORT",slot=slot,success=1,b0=0,b1=0,mask=5,notified=5,bytes=f"{len(value)},0,{len(value)}")
            for j,cta in ((2,0),(3,2)):
                c.row(lines[at+j],"READBACK",slot=slot,cta=cta,bytes=value.hex())

    span=c.run("shape-span-denied",c.sim,3,a_record,a_image,over_record,b_image).stdout.decode("ascii").splitlines()
    c.verify(len(span)==3,"stock validation reached completion")
    c.row(span[0],"SUMMARY",result="rejected",meta_read=4,device_read=0,device_write=0,
          completion_b=0,lsu_rows=0,staged=64,qualified=0,retired=0,live=1)
    c.row(span[2],"INGEST",slot=1,status=4,beats=2,staged=0)
    blocked=c.run("compressed-rank2-denied",c.sim,2,a_record,a_image,unsupported,b_image).stdout.decode("ascii").splitlines()
    c.verify(len(blocked)==1,"unsupported profile produced transport activity")
    c.row(blocked[0],"SUMMARY",result="malformed-input",cycles=0,meta_read=0,device_read=0,lsu_rows=0)
    print(f"PASS p177_le128_affine2_tool checks={c.checks} runs={c.processes}")


if __name__=="__main__":
    main()

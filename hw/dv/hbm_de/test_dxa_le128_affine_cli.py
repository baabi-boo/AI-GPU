#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Author up to five plain affine axes and verify actual modeled readback."""
import argparse
from itertools import product
from pathlib import Path
import runpy


def expected(base, source, width, axes, fill, image):
    words=[]
    for reverse in product(*(range(a[1]) for a in reversed(axes))):
        coord=tuple(i+a[3] for i,a in zip(reversed(reverse),axes,strict=True))
        if any(not 0<=i<a[0] for i,a in zip(coord,axes,strict=True)):
            words.append(fill.to_bytes(8,"little")[:width])
            continue
        offset=source-base+sum(i*a[2] for i,a in zip(coord,axes,strict=True))
        assert 0<=offset<=len(image)-width
        words.append(image[offset:offset+width])
    return b"".join(words)


def main():
    parser=argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--tool",type=Path,required=True)
    parser.add_argument("--simulator",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    common=Path(__file__).with_name("test_dxa_le128_snappy_cli.py")
    c=runpy.run_path(str(common))["Check"](parser.parse_args())
    a_axes=((3,2,1,-1),(2,2,4,0),(2,2,8,0),(2,2,16,0),(2,2,32,0))
    b_axes=((3,3,3,1),(3,2,12,1),(3,2,48,0))
    four=((2,2,2,0),(2,2,7,0),(2,2,13,0),(2,2,19,0))
    pa=bytes((37*i+7)&255 for i in range(384))
    pb=bytes((29*i+51)&255 for i in range(384))
    fa=c.put("a.payload",pa);fb=c.put("b.payload",pb)

    def pack(name,source,width,axes,fill):
        args=["pack-affine","--source",hex(source),"--element-bits",str(width*8),"--fill",hex(fill)]
        fields=[(8,16,source,False),(86,94,fill,False)]
        result=width
        for j,(shape,extent,stride,origin) in enumerate(axes):
            axis=f"{shape}:{extent}:{stride}"
            if origin:
                axis+=f":{origin}"
            args.extend(("--axis",axis))
            result*=extent
            for start,end,val,signed in ((16+2*j,18+2*j,shape,False),(26+2*j,28+2*j,extent,False),
                                         (36+4*j,40+4*j,origin,True),(56+6*j,62+6*j,stride,False)):
                fields.append((start,end,val,signed))
        fields.append((94,98,result,False))
        data=c.run(name,c.tool,0,*args).stdout
        c.verify(len(data)==128 and data[:8]==b"DXA2"+bytes((1,len(axes),width.bit_length()-1,0)),
                 f"{name} canonical header")
        for a,b,value,signed in fields:
            c.verify(int.from_bytes(data[a:b],"little",signed=signed)==value,f"{name} field {a}:{b} differs")
        for i in range(len(axes),5):
            c.verify(not any(data[16+2*i:18+2*i]+data[26+2*i:28+2*i]+data[36+4*i:40+4*i]+data[56+6*i:62+6*i]),
                     f"{name} inactive axis data")
        c.verify(not any(data[98:]),f"{name} unexpected trailer fields")
        return c.put(name+".le128",data),data

    a,_=pack("rank5",0x23d,1,a_axes,0xe3)
    b,_=pack("rank3",0x580,2,b_axes,0xf920)
    a4,_=pack("rank4",0x207,2,four,0)
    over,_=pack("b-stock-overflow",0x581,2,b_axes,0xf920)
    _,one=pack("rank1-using-ordered-axes",0x23c,4,((3,1,4,0),),0)
    plain=c.run("rank1-legacy",c.tool,0,"pack","--source","0x23c","--shape","3",
                "--extent","1","--element-bits","32").stdout
    c.verify(plain==one,"common plain rank-one authoring must stay byte-identical")
    inspect=c.run("rank5-inspect",c.tool,0,"inspect",a).stdout.decode("ascii").splitlines()
    for field in ("rank=5","expected_bytes=32","axis[0] shape=3 extent=2 origin=-1 stride=1",
                  "axis[4] shape=2 extent=2 origin=0 stride=32"):
        c.verify(inspect.count(field)==1,f"inspection missing {field}")
    invalid=c.run("invalid-axis-colon",c.tool,2,"pack-affine","--source","0x200","--element-bits","8","--axis","2:2::0")
    c.verify(not invalid.stdout and bool(invalid.stderr),"invalid axis grammar wrote output")
    for name,a_rec,values in (("rank5-rank3",a,(expected(0x200,0x23d,1,a_axes,0xe3,pa),expected(0x480,0x580,2,b_axes,0xf920,pb))),
                              ("rank4-rank3",a4,(expected(0x200,0x207,2,four,0,pa),expected(0x480,0x580,2,b_axes,0xf920,pb)))):
        lines=c.run(name,c.sim,0,a_rec,fa,b,fb).stdout.decode("ascii").splitlines()
        c.verify(len(lines)==9,"expected actual reports and both CTA readbacks")
        c.row(lines[0],"SUMMARY",result="complete",completion_b=4,lsu_rows=8,staged=128,qualified=128,retired=128)
        for slot,val in enumerate(values):
            at=1+4*slot
            c.row(lines[at],"INGEST",slot=slot,status=0,staged=1)
            c.row(lines[at+1],"REPORT",slot=slot,success=1,b0=0,b1=0,mask=5,notified=5,bytes=f"{len(val)},0,{len(val)}")
            for i,cta in ((2,0),(3,2)):
                c.row(lines[at+i],"READBACK",slot=slot,cta=cta,bytes=val.hex())
    bad=c.run("full-shape-overflow",c.sim,3,a,fa,over,fb).stdout.decode("ascii").splitlines()
    c.verify(len(bad)==3,"stock source span denial must not expose completion")
    c.row(bad[0],"SUMMARY",result="rejected",meta_read=4,device_read=0,device_write=0,completion_b=0,
          lsu_rows=0,staged=64,qualified=0,retired=0,live=1)
    c.row(bad[2],"INGEST",slot=1,status=4,beats=2,staged=0)
    print(f"PASS p178_le128_affine_tool checks={c.checks} runs={c.processes}")


if __name__=="__main__":
    main()

#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise caller Snappy blocks through the stock guarded DXA engine."""
import argparse
from pathlib import Path
import subprocess


def wire(source, width, extent, input_bytes, codec=1):
    """Independently construct the small rank-one canonical LE128 fixture."""
    data = bytearray(128)
    compressed = input_bytes != 0
    data[:8] = b"DXA2" + bytes((1, 1, width.bit_length() - 1, 8 | codec << 4 if compressed else 0))
    data[8:16] = source.to_bytes(8, "little")
    data[16:18] = extent.to_bytes(2, "little")
    data[26:28] = extent.to_bytes(2, "little")
    data[56:62] = width.to_bytes(6, "little")
    data[94:98] = (width * extent).to_bytes(4, "little")
    data[98:102] = input_bytes.to_bytes(4, "little")
    return data


def image(base, source, block):
    data = bytearray((19 * i + 23) & 255 for i in range(384))
    at = source - base
    assert 0 <= at <= len(data) - len(block)
    data[at:at + len(block)] = block
    return data


class Proof:
    def __init__(self, args):
        self.exe = args.simulator.resolve(strict=True)
        self.out = args.out.resolve()
        self.out.mkdir()
        self.runs = 0
        self.checks = 0

    def check(self, ok, why):
        if not ok:
            raise AssertionError(why)
        self.checks += 1

    def write(self, name, blob):
        path = self.out / name
        with path.open("xb") as f:
            f.write(blob)
        return path

    def run(self, name, code, a, data_a, b, data_b):
        args = (self.exe, a, data_a, b, data_b)
        r = subprocess.run(args, check=False, timeout=60, capture_output=True)
        self.runs += 1
        self.write(name+".stdout",r.stdout)
        self.write(name+".stderr",r.stderr)
        self.check(r.returncode==code,f"{name} returned {r.returncode}: {r.stdout!r} {r.stderr!r}")
        self.check(not r.stderr,f"{name} unsolicited stderr: {r.stderr!r}")
        return r.stdout.decode("ascii").splitlines()

    def line(self, line, label, **want):
        columns=line.split()
        self.check(bool(columns) and columns[0]==label,f"expected {label}: {line}")
        fields=dict(c.split("=",1) for c in columns[1:])
        self.check(len(fields)==len(columns)-1,f"duplicated field: {line}")
        for key,value in want.items():
            self.check(fields.get(key)==str(value),f"{label}.{key}: expected {value}, got {fields.get(key)}")

    def full(self, lines, values):
        self.check(len(lines)==9,"complete pair lacks actual report or readback")
        self.line(lines[0],"SUMMARY",result="complete",meta_read=4,device_committed=4,device_error=0,
                  completion_b=4,lsu_rows=sum(2 if len(x)<=4 else 4 for x in values),
                  staged=128,qualified=128,retired=128,live=0)
        for slot,expected in enumerate(values):
            i=1+4*slot
            identity={"slot":slot,"ticket":64*(slot+1),"epoch":292+slot,"tag":167}
            self.line(lines[i],"INGEST",**identity,status=0,beats=2,staged=1)
            self.line(lines[i+1],"REPORT",**identity,success=1,b0=0,b1=0,publish=0,publish_bytes=128,
                      fetch_valid=1,fetch=0,beats=2,child=1,mask=5,notified=5,outcome=0,status=0,codec=0,
                      bytes=f"{len(expected)},0,{len(expected)}",lease_fault=0)
            for at,cta in ((2,0),(3,2)):
                self.line(lines[i+at],"READBACK",slot=slot,cta=cta,bytes=expected.hex())

    def deny(self, lines, *, result, status):
        self.check(len(lines)==(1 if result=="malformed-input" else 3),"unexpected downstream event")
        self.line(lines[0],"SUMMARY",result=result,device_read=0,device_write=0,completion_b=0,lsu_rows=0)
        if result=="malformed-input":
            self.line(lines[0],"SUMMARY",cycles=0,meta_read=0,meta_write=0,staged=0,qualified=0,retired=0,live=0)
        else:
            self.line(lines[0],"SUMMARY",meta_read=4,meta_committed=4,staged=64,qualified=0,retired=0,live=1)
            self.line(lines[2],"INGEST",slot=1,ticket=128,epoch=293,tag=167,status=status,beats=2,staged=0)


def main():
    parser=argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--simulator",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    p=Proof(parser.parse_args())
    # Snappy output length, one literal, COPY_2 with a real overlapping match.
    # A straddles a physical source beat; B ends exactly at the stock aperture.
    raw_a=bytes.fromhex("18 0c 91 2b 37 e4 4e 04 00")
    raw_b=bytes.fromhex("24 10 63 d2 17 95 0b 7a 05 00")
    a=p.write("a-snappy.le128",wire(0x23f,2,12,len(raw_a)))
    data_a=p.write("a-snappy.payload",image(0x200,0x23f,raw_a))
    b=p.write("b-snappy.le128",wire(0x5f6,4,9,len(raw_b)))
    data_b=p.write("b-snappy.payload",image(0x480,0x5f6,raw_b))
    expected_a=bytes.fromhex("91 2b 37 e4")*6
    expected_b=(bytes.fromhex("63 d2 17 95 0b")*8)[:36]
    p.full(p.run("two-snappy",0,a,data_a,b,data_b),(expected_a,expected_b))
    changed=bytearray(raw_b)
    changed[3]=0xec
    changed_b=p.write("b-changed-literal.payload",image(0x480,0x5f6,changed))
    changed_expected=(bytes.fromhex("63 ec 17 95 0b")*8)[:36]
    p.check(changed_expected!=expected_b,"invalid caller-data control")
    p.full(p.run("changed-literal",0,a,data_a,b,changed_b),(expected_a,changed_expected))
    plain=p.write("b-plain.le128",wire(0x480,4,1,0))
    plain_data=bytes(image(0x480,0x480,bytes.fromhex("de ae 14 0f")))
    plain_file=p.write("b-plain.payload",plain_data)
    p.full(p.run("mixed",0,a,data_a,plain,plain_file),(expected_a,plain_data[:4]))

    bad_offset=bytearray(raw_b)
    bad_offset[-2]=0
    bad_file=p.write("b-offset-zero.payload",image(0x480,0x5f6,bad_offset))
    denied=p.run("invalid-copy-offset",3,a,data_a,b,bad_file)
    p.check(len(denied)==5,"codec rejection should retain two original paid reports and no LSU dump")
    p.line(denied[0],"SUMMARY",result="rejected",completion_b=4,lsu_rows=0)
    p.line(denied[1],"INGEST",slot=0,status=0,beats=2,staged=1)
    p.line(denied[2],"REPORT",slot=0,success=1,b0=0,b1=0,mask=5,notified=5,bytes="24,0,24")
    p.line(denied[3],"INGEST",slot=1,status=0,beats=2,staged=1)
    p.line(denied[4],"REPORT",slot=1,success=0,b0=0,b1=0,child=1,mask=5,notified=5,outcome=2,status=5,
           codec=3,bytes="4,0,4",lease_fault=0)
    outside=p.write("b-outside.le128",wire(0x5f7,4,9,len(raw_b)))
    p.deny(p.run("bad-compressed-span",3,a,data_a,outside,data_b),result="rejected",status=4)
    excess=p.write("b-input-385.le128",wire(0x480,4,9,385))
    p.deny(p.run("oversize-stock-compressed-span",3,a,data_a,excess,data_b),result="rejected",status=4)
    other=p.write("b-reserved-codec.le128",wire(0x5f6,4,9,len(raw_b),codec=3))
    p.deny(p.run("noncanonical-codec",2,a,data_a,other,data_b),result="malformed-input",status=0)
    print(f"PASS p173_guarded_sim_snappy checks={p.checks} runs={p.runs}")


if __name__=="__main__":
    main()

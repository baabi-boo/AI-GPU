#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise the real record-authoring process, with optional stock simulator round-trip."""
import argparse
from pathlib import Path
import subprocess


class Check:
    def __init__(self, args):
        self.tool = args.tool.resolve(strict=True)
        self.sim = args.simulator.resolve(strict=True) if args.simulator else None
        self.out = args.out.resolve()
        self.out.mkdir()
        self.count = 0
        self.runs = 0

    def check(self, value, msg):
        if not value:
            raise AssertionError(msg)
        self.count += 1

    def write(self, name, raw):
        path = self.out / name
        with path.open("xb") as f:
            f.write(raw)
        return path

    def invoke(self, label, target, expected, *args):
        result = subprocess.run((target, *args), check=False, timeout=60, capture_output=True)
        self.write(label + ".stdout", result.stdout)
        self.write(label + ".stderr", result.stderr)
        self.runs += 1
        self.check(result.returncode == expected,
                   f"{label}: expected exit {expected}, got {result.returncode}; {result.stderr!r}")
        return result

    def pack(self, label, fields):
        run = self.invoke(label, self.tool, 0, "pack", *fields)
        self.check(len(run.stdout) == 128 and not run.stderr, f"{label}: stdout must be exactly one record")
        file = self.write(label + ".le128", run.stdout)
        return file, run.stdout

    def readback(self, label, line, wanted):
        token = line.split()
        self.check(bool(token) and token[0] == label, f"{label}: missing output: {line}")
        fields = dict(x.split("=", 1) for x in token[1:])
        for name, val in wanted.items():
            self.check(fields.get(name) == str(val), f"{label}.{name}: expected {val}, got {fields.get(name)}")


def verify_wire(c, raw, *, source, width, shape, extent, origin, stride, fill):
    c.check(raw[:8] == b"DXA2" + bytes((1, 1, width.bit_length() - 1, 0)), "unexpected header")
    for lo, hi, expected, signed in (
        (8, 16, source, False), (16, 18, shape, False), (26, 28, extent, False),
        (36, 40, origin, True), (56, 62, stride, False), (86, 94, fill, False),
        (94, 98, extent * width, False), (98, 102, 0, False),
    ):
        c.check(int.from_bytes(raw[lo:hi], "little", signed=signed) == expected,
                f"wire field [{lo}:{hi}] does not encode {expected}")
    unused = ((18,26),(28,36),(40,56),(62,86),(102,128))
    c.check(all(not any(raw[lo:hi]) for lo,hi in unused), "unused or rank-excluded fields must be zero")


def tool_path(c):
    fa, a = c.pack("left-pack",
        ("--source","0x23f","--shape","4","--extent","6","--element-bits","16",
         "--origin","-1","--stride","3","--fill","0x6d52"))
    verify_wire(c, a, source=0x23f, width=2, shape=4, extent=6, origin=-1, stride=3, fill=0x6d52)
    fb, b = c.pack("right-pack",
        ("--extent","9","--element-bits","32","--source","1500","--shape","9"))
    verify_wire(c, b, source=0x5dc, width=4, shape=9, extent=9, origin=0, stride=4, fill=0)
    fc, span = c.pack("outside-window-pack",
        ("--source","0x5ff","--shape","2","--extent","2","--element-bits","8"))
    verify_wire(c, span, source=0x5ff, width=1, shape=2, extent=2, origin=0, stride=1, fill=0)
    inspects = (
        ("left", fa, {"source":"0x23f","element_bits":"16","fill":"0x6d52","expected_bytes":"12"},
         "axis[0] shape=4 extent=6 origin=-1 stride=3"),
        ("right", fb, {"source":"0x5dc","element_bits":"32","fill":"0x0","expected_bytes":"36"},
         "axis[0] shape=9 extent=9 origin=0 stride=4"),
    )
    for name,path,fields,axis in inspects:
        ans = c.invoke(name + "-inspect", c.tool, 0, "inspect", path)
        c.check(not ans.stderr, f"{name}: valid inspect emitted stderr")
        lines = ans.stdout.decode("ascii").splitlines()
        c.check(lines.count(axis) == 1, f"{name}: incorrect axis fields")
        for key,val in {"format":"le128","rank":"1","compressed":"no",**fields}.items():
            c.check(lines.count(f"{key}={val}") == 1, f"{name}: incorrect canonical {key}")
    noncanonical = bytearray(b)
    noncanonical[-1] = 1
    for name,raw in (("truncated",a[:-1]),("oversize",a+b"\0"),("reserved-bit",noncanonical)):
        f = c.write(name + ".le128", raw)
        ans = c.invoke(name + "-inspect", c.tool, 2, "inspect", f)
        c.check(not ans.stdout and bool(ans.stderr), f"{name}: invalid record exposed fields")
    missing = c.invoke("missing-inspect", c.tool, 3, "inspect", c.out/"does-not-exist.le128")
    c.check(not missing.stdout and bool(missing.stderr), "missing input exposed fields")
    req = ("--source","0x200","--shape","1","--extent","1","--element-bits","32")
    invalid = {
        "duplicate-source":("pack", *req, "--source","0x480"),
        "invalid-width":("pack", "--source","0x200","--shape","1","--extent","1","--element-bits","64"),
        "too-many-bytes":("pack", "--source","0x200","--shape","10","--extent","10","--element-bits","32"),
        "trailing-source-junk":("pack","--source","0x20x","--shape","1","--extent","1","--element-bits","32"),
        "wrong-sign":("pack", "--source","-1","--shape","1","--extent","1","--element-bits","32"),
        "unknown-option":("pack", *req,"--window","0x200"),
        "out-of-range-origin":("pack", *req,"--origin","-257"),
    }
    for name,args in invalid.items():
        ans = c.invoke(name, c.tool, 2, *args)
        c.check(not ans.stdout and bool(ans.stderr), f"{name}: rejected pack must not produce binary output")
    return fa, fb, fc


def sim_path(c, fa, fb, fc):
    left = bytes((i * 19 + 17) & 255 for i in range(384))
    right = bytes((i * 29 + 67) & 255 for i in range(384))
    a = c.write("a.payload", left)
    b = c.write("b.payload", right)
    out = c.invoke("roundtrip", c.sim, 0, fa, a, fb, b).stdout.decode("ascii").splitlines()
    c.check(len(out) == 9, "incomplete stock CLI round trip")
    c.readback("SUMMARY", out[0], {"result":"complete","meta_read":4,"completion_b":4,"lsu_rows":8,
                                   "staged":128,"qualified":128,"retired":128,"live":0})
    fill_prefix = bytes.fromhex("526d")
    expected_left = fill_prefix + b"".join(left[i:i+2] for i in (63,66,69,72)) + fill_prefix
    expected_right = right[-36:]
    for slot,data in enumerate((expected_left,expected_right)):
        at = 1 + 4 * slot
        c.readback("INGEST", out[at], {"slot":slot,"status":0,"staged":1})
        c.readback("REPORT", out[at+1], {"slot":slot,"success":1,"mask":5,"notified":5,
                                      "bytes":f"{len(data)},0,{len(data)}"})
        for i,cta in ((2,0),(3,2)):
            c.readback("READBACK", out[at+i], {"slot":slot,"cta":cta,"bytes":data.hex()})
    rejected = c.invoke("stock-authorizes-span", c.sim, 3, fa, a, fc, b).stdout.decode("ascii").splitlines()
    c.check(len(rejected) == 3, "stock bad-span path exposed a completion or readback")
    c.readback("SUMMARY", rejected[0], {"result":"rejected","meta_read":4,"device_read":0,
                                       "device_write":0,"completion_b":0,"lsu_rows":0,
                                       "staged":64,"qualified":0,"retired":0,"live":1})
    c.readback("INGEST", rejected[2], {"slot":1,"status":4,"beats":2,"staged":0})


def main():
    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("--tool", type=Path, required=True)
    p.add_argument("--simulator", type=Path)
    p.add_argument("--out", type=Path, required=True)
    c = Check(p.parse_args())
    files = tool_path(c)
    if c.sim:
        sim_path(c, *files)
    print(f"PASS p172_le128_tool mode={'roundtrip' if c.sim else 'host'} checks={c.count} runs={c.runs}")


if __name__ == "__main__":
    main()

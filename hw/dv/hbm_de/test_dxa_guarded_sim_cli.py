#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh-process proof using caller-supplied bytes and stock LSU readback."""
import argparse
from pathlib import Path
import subprocess

cli = argparse.ArgumentParser(allow_abbrev=False)
cli.add_argument("--simulator", type=Path, required=True)
cli.add_argument("--out", type=Path, required=True)
args = cli.parse_args()
exe = args.simulator.resolve(strict=True)
out = args.out.resolve()
out.mkdir()
checks = 0

def check(ok, message):
    global checks
    if not ok:
        raise AssertionError(message)
    checks += 1

def put(n, data):
    path = out / n
    with path.open("xb") as stream:
        stream.write(data)
    return path

def records(source):
    # Independent fixed P168 LE128 literal. Source is the only varying field.
    result = bytearray.fromhex(
        "44584132010102003d0200000000000005000000000000000000050000000000"
        "0000000000000000000000000000000000000000000000000400000000000000"
        "0000000000000000000000000000000000000000000000000000000000001400"
        "0000000000000000000000000000000000000000000000000000000000000000"
    )
    check(len(result) == 128, "invalid literal size")
    result[8:12] = source.to_bytes(4, "little")
    return bytes(result)

def run(label, expected_rc, *params):
    completed = subprocess.run((exe, *params), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               timeout=60, check=False)
    put(label + ".stdout", completed.stdout)
    put(label + ".stderr", completed.stderr)
    check(completed.returncode == expected_rc, f"{label} exit mismatch: {completed.returncode}")
    check(completed.stderr == b"" or expected_rc == 2, f"{label} emitted unexpected stderr")
    return completed.stdout.decode("ascii").splitlines()

def row(line, label):
    fields = line.split()
    check(bool(fields) and fields[0] == label, "unexpected output label")
    result = dict(x.split("=", 1) for x in fields[1:])
    check(len(result) == len(fields)-1, "duplicate output field")
    return result

def counts(row_fields, **expected):
    for name, value in expected.items():
        check(row_fields.get(name) == str(value), f"{name}: expected {value} got {row_fields.get(name)}")

a = put("a.le128", records(0x23d))
b = put("b.le128", records(0x4bd))
bad_span = put("valid-bad-span.le128", records(0x23d))
varying_readbacks = []
for batch in (0, 1):
    left = bytes((i*19+17+batch*91) & 255 for i in range(384))
    right = bytes((i*29+67+batch*103) & 255 for i in range(384))
    first = put(f"a{batch}.payload", left)
    second = put(f"b{batch}.payload", right)
    lines = run(f"sample-{batch}", 0, a, first, b, second)
    check(len(lines) == 9, "output lacks the expected paid records and four readbacks")
    summary = row(lines[0], "SUMMARY")
    counts(summary, result="complete", meta_write=4, meta_committed=4, meta_read=4, meta_error=0,
           device_write=4, device_committed=4, device_error=0, completion_b=4, lsu_rows=8,
           staged=128, qualified=128, retired=128, live=0)
    check(0 < int(summary["cycles"]) < 16_000 and int(summary["device_read"]) > 4,
          "no actual in-bound modeled device read traffic")
    current=[]
    for i, payload in enumerate((left, right)):
        j=1+4*i
        counts(row(lines[j],"INGEST"),slot=i,ticket=64*(i+1),epoch=292+i,tag=167,status=0,beats=2,staged=1)
        counts(row(lines[j+1],"REPORT"),slot=i,ticket=64*(i+1),epoch=292+i,tag=167,success=1,b0=0,b1=0,
               publish=0,publish_bytes=128,fetch_valid=1,fetch=0,beats=2,corrected=0,
               child=1,mask=5,notified=5,outcome=0,status=0,codec=0,bytes="20,0,20",lease_fault=0)
        wanted=payload[61:81].hex()
        for cta in (0,2):
            counts(row(lines[j+2+cta//2],"READBACK"),slot=i,cta=cta,bytes=wanted)
            current.append(wanted)
    varying_readbacks.append(current)
check(all(a != b for a,b in zip(*varying_readbacks, strict=True)),
      "new caller payloads did not change all actual stock LSU readbacks")

lines=run("good-wire-bad-span",3,a,out/"a0.payload",bad_span,out/"b0.payload")
check(len(lines)==3,"rejected batch exposed invalid completion or readback")
s=row(lines[0],"SUMMARY")
counts(s,result="rejected",meta_write=4,meta_committed=4,meta_read=4,meta_error=0,
       device_read=0,device_write=0,completion_b=0,lsu_rows=0,staged=64,qualified=0,retired=0,live=1)
counts(row(lines[1],"INGEST"),slot=0,ticket=64,epoch=292,tag=167,status=0,beats=2,staged=1)
counts(row(lines[2],"INGEST"),slot=1,ticket=128,epoch=293,tag=167,status=4,beats=2,staged=0)

malformed=bytearray(records(0x4bd))
malformed[116]=1
lines=run("malformed-le128",2,a,out/"a0.payload",put("malformed.le128",malformed),out/"b0.payload")
check(len(lines)==1,"malformed input entered the simulated transport")
counts(row(lines[0],"SUMMARY"),result="malformed-input",cycles=0,meta_write=0,meta_read=0,
       device_read=0,device_write=0,completion_b=0,lsu_rows=0,staged=0,qualified=0,retired=0,live=0)

short=put("short.payload", bytes(383))
extra=put("too-long.payload", bytes(385))
check(not run("short-payload",2,a,short,b,out/"b0.payload"),"short input entered the model")
check(not run("oversize-payload",2,a,out/"a0.payload",b,extra),"oversize input entered the model")
lines=run("help",0,"--help")
check(bool(lines) and lines[0].startswith("Usage: dxa-guarded-sim"),"opt-in command lacks usable help")
print(f"PASS p170_standalone_guarded_sim checks={checks} runs=7")

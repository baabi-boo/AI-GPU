#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare a genuinely accepted guarded result to independent signed arithmetic."""
import argparse
import gzip
import json
from pathlib import Path
import runpy
import struct
import subprocess


def reference(body: bytes) -> bytes:
    samples=struct.unpack("128b",body)
    # Two depth-8 segments: four A rows, then four B rows in each segment.
    acc=[sum(samples[segment*64+i*8+k]*samples[segment*64+(4+j)*8+k]
             for segment in range(2) for k in range(8))
         for i in range(4) for j in range(4)]
    return struct.pack("<16i",*acc)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    for role in ("binary","clean-proof","output"):
        cli.add_argument("--"+role,type=Path,required=True)
    a=cli.parse_args()
    binary,prior,out=map(Path.resolve,(a.binary,a.clean_proof,a.output))
    helper=runpy.run_path(str(Path(__file__).with_name("test_dxa_cold_kpair_sim.py")))
    sha,fields=helper["h"],helper["fields"]
    prior_receipt=json.loads((prior/"receipt.json").read_bytes())
    elf_digest=sha(binary)
    if prior_receipt["elf_sha256"]!=elf_digest:
        raise ValueError("payload and metadata must use the same executable")
    valid,invalid=prior/"valid.gz",prior/"bad_crc.gz"
    for name,source in (("valid",valid),("bad_crc",invalid)):
        if sha(source)!=prior_receipt["cases"][name]["input_sha256"]:
            raise ValueError("receipt and fixture disagree: "+name)
    expected=reference(gzip.decompress(valid.read_bytes()))
    out.mkdir(parents=True,exist_ok=False)
    result={}
    for case,source,case_flags,exit_code in (
        ("valid",valid,(),0),("bad_crc",invalid,(),2),
        ("failed_write",valid,("--fail-destination-write",),2),
    ):
        call=subprocess.run((str(binary),"--binary-result",*case_flags,str(source)),
                            cwd=out,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                            check=False,timeout=90)
        data,trace=out/(case+".bin"),out/(case+".log")
        data.write_bytes(call.stdout)
        trace.write_bytes(call.stderr)
        if call.returncode!=exit_code or call.stdout!=(expected if not exit_code else b""):
            raise RuntimeError(case+": independent result bytes or exact exit changed")
        lines=call.stderr.decode().splitlines()
        stats=fields(lines[0],"DXA_COLD_KPAIR_SIM")
        payload=fields(lines[-1],"DXA_COLD_KPAIR_PAYLOAD")
        if exit_code==0:
            expected_scope=dict(paid="1",held="11",epoch=str(0x15e09031),descriptor=str(0x72),
                                dst=str(0x300),export_tag=str(0x9b),verify_tag=str(0x87))
            if payload!=expected_scope or stats["write_closed"]!="1" or stats["verified_bytes"]!="64":
                raise RuntimeError("authorized payload was not a genuine scoped post-close transfer")
        elif any(int(value) for value in payload.values()) or stats["verified_bytes"]!="0":
            raise RuntimeError(case+": failed job exposed or paid data")
        result[case]={"exit_code":call.returncode,"input_sha256":sha(source),"payload_sha256":sha(data),
                      "status_sha256":sha(trace),"payload_bytes":len(call.stdout),
                      "scope":payload,"stock_counters":stats}
    (out/"receipt.json").write_text(json.dumps({"elf_sha256":elf_digest,"cases":result},
                                               sort_keys=True,indent=2)+"\n")
    print("P221_PAID_RESULT_FILE_PASS words=16 bytes=64 rejected_cases=2")


if __name__=="__main__":
    main()

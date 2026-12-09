#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Send real valid and CRC-invalid gzip files through one compiled product CLI."""
import argparse
import gzip
from hashlib import file_digest
import json
from pathlib import Path
import re
import subprocess

FIXTURE="4ff634b2d193a9b76af01d4b3d477c89625aedf24de6853195607d430a4830cf"


def h(p):
    with p.open("rb") as f:
        return file_digest(f,"sha256").hexdigest()


def fields(line,prefix):
    match=line.split()
    if not match or match[0]!=prefix:
        raise ValueError("wrong original CLI receipt: "+line)
    return dict(item.split("=",1) for item in match[1:])


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for role in ("source","binary","output"):
        p.add_argument("--"+role,type=Path,required=True)
    a=p.parse_args()
    src,exe,out=map(Path.resolve,(a.source,a.binary,a.output))
    fixture=src/"hw/dv/hbm_de/p159_gzip_kpair_fixture.hpp"
    if h(fixture)!=FIXTURE:
        raise ValueError("unexpected test input source")
    text=fixture.read_text()
    begin=text.index(" member{"); end=text.index("};",begin)
    frame=bytes(int(x,16) for x in re.findall(r"0x[0-9a-fA-F]{2}\b",text[begin:end]))
    if len(frame)!=151 or len(gzip.decompress(frame))!=128:
        raise ValueError("wrong known-good gzip input")
    bad=bytearray(frame); bad[-8]^=0x01
    out.mkdir(parents=True,exist_ok=False)
    results={}
    for name,data,exit_code in (("valid",frame,0),("bad_crc",bytes(bad),2)):
        path=out/(name+".gz"); path.write_bytes(data)
        result=subprocess.run((str(exe),str(path)),cwd=out,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                              check=False,timeout=90)
        log=out/(name+".log"); log.write_bytes(result.stdout)
        if result.returncode!=exit_code:
            raise RuntimeError(f"{name} returned {result.returncode}; see emitted log")
        cli,imported=result.stdout.decode().splitlines()
        m=fields(cli,"DXA_COLD_KPAIR_SIM")
        i=fields(imported,"DXA_COLD_KPAIR_IMPORT")
        values={key:int(v) for key,v in m.items() if key!="outcome"}
        if (values["timed_out"] or values["undrained"] or not values["media_idle"] or
                values["prepare_held"]<11 or values["boot_held"]<11):
            raise RuntimeError(name+": original host held acceptance was not exercised")
        if name=="valid":
            if (m["outcome"],values["commands"],values["phy_writes"],values["phy_reads"],
                values["phy_paid"],values["host_paid"],values["verified_bytes"],values["write_closed"])!=("complete",10,4,25,29,7,64,1):
                raise RuntimeError("valid caller work did not perform the real stock path")
            if values["verify_held"]<11 or i!=dict(status="0",de_status="0",gzip_status="0",tmem_paid="3",rows="3"):
                raise RuntimeError("valid caller did not claim exact original import and held verify")
        elif (m["outcome"],values["commands"],values["phy_writes"],values["phy_reads"],
              values["phy_paid"],values["host_paid"],values["verified_bytes"],values["write_closed"],values["verify_held"],i)!=(
              "device_failure",6,3,24,27,3,0,0,0,dict(status="1",de_status="2",gzip_status="5",tmem_paid="0",rows="0")):
            raise RuntimeError("CRC reject lost original error or leaked downstream work")
        results[name]={"exit_code":result.returncode,"input_sha256":h(path),
                       "stdout_sha256":h(log),"run":m,"import":i}
    (out/"receipt.json").write_text(json.dumps({
        "source_input_sha256":FIXTURE,"elf_sha256":h(exe),"cases":results},indent=2,sort_keys=True)+"\n")
    print("P219_STOCK_COLD_CLIENT_FILE_PASS cases=2 valid_verify_bytes=64 crc_downstream_commands=0")


if __name__=="__main__":
    main()

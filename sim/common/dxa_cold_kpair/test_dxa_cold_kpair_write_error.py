#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Replay a real paid destination WRITE failure through the opt-in model."""
import argparse
import json
from pathlib import Path
import runpy
import subprocess


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for role in ("binary","clean-proof","output"):
        parser.add_argument("--"+role,type=Path,required=True)
    args=parser.parse_args()
    binary,prior,out=map(Path.resolve,(args.binary,args.clean_proof,args.output))
    helper=runpy.run_path(str(Path(__file__).with_name("test_dxa_cold_kpair_sim.py")))
    digest=helper["h"]
    parse=helper["fields"]
    green=json.loads((prior/"receipt.json").read_bytes())
    if digest(binary)!=green["elf_sha256"]:
        raise ValueError("clean and write fault must use one exact executable")
    data=prior/"valid.gz"
    if digest(data)!=green["cases"]["valid"]["input_sha256"]:
        raise ValueError("write fault must use the original valid file without a content change")
    out.mkdir(parents=True,exist_ok=False)
    argv=(str(binary),"--fail-destination-write",str(data))
    result=subprocess.run(argv,cwd=out,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                          timeout=90,check=False)
    stdout=out/"failed-write.log"
    stdout.write_bytes(result.stdout)
    if result.returncode!=2:
        raise RuntimeError("genuine hardware-model device error must return 2")
    summary,imported,failed=result.stdout.decode().splitlines()
    values=parse(summary,"DXA_COLD_KPAIR_SIM")
    imported=parse(imported,"DXA_COLD_KPAIR_IMPORT")
    failure=parse(failed,"DXA_COLD_KPAIR_EXPORT")
    for k,v in dict(outcome="device_failure",commands="9",phy_writes="3",phy_reads="24",
                    phy_paid="28",host_paid="6",write_closed="1",verified_bytes="0",
                    media_idle="1",undrained="0",timed_out="0",verify_held="0").items():
        if values.get(k)!=v:
            raise RuntimeError(f"failed output write misreported {k} (see emitted original log)")
    if imported!=green["cases"]["valid"]["import"]:
        raise RuntimeError("early import changed rather than original paid output write")
    if failure!=dict(epoch=str(0x15e09031),descriptor=str(0x72),dst=str(0x300),tag=str(0x9b),
                     status="4",bytes="0",write_status="5",write_paid="1",write_error="1",
                     corrected="0",export_held="11",verifier_commands="0",issued_phy_writes="4",injected_write_errors="1"):
        raise RuntimeError("did not retain and pay the exact held failed output response")
    receipt={"outcome":values,"export":failure,"import":imported,"argv":argv,
             "input_sha256":digest(data),"elf_sha256":digest(binary),
             "stdout_sha256":digest(stdout),"exit_code":result.returncode}
    (out/"receipt.json").write_text(json.dumps(receipt,indent=2,sort_keys=True)+"\n")
    print("P220_PAID_OUTPUT_WRITE_ERROR_PASS destination_writes_committed=0 write_closed=1 verifier_commands=0")


if __name__=="__main__":
    main()

# SPDX-License-Identifier: Apache-2.0
"""Compare the two actual stock load terminals with independent decoded bytes."""
import argparse
import gzip
import json
from pathlib import Path
import runpy
import subprocess


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--binary",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    exe=args.binary.resolve(strict=True)
    out=args.output.resolve()
    out.mkdir()
    home=Path(__file__).parent
    helper=runpy.run_path(str(home/"test_dxa_cold_kpair_sim.py"))
    original=runpy.run_path(str(home/"test_dxa_cold_kpair_raw.py"))["cases_for"]("lz4")[0]
    reference=runpy.run_path(str(home/"test_dxa_cold_kpair_paid_result.py"))["reference"]
    h,fields=helper["h"],helper["fields"]
    original_frame=out/"first.input"
    original_frame.write_bytes(gzip.compress(original,mtime=0))
    independent_rows=bytes(x ^ ((i*69+157)&255) for i,x in enumerate(original))
    if len(independent_rows)!=128 or original==independent_rows:
        raise ValueError("distinct second decoded tile required")
    fresh=gzip.compress(independent_rows,mtime=0)
    broken=bytearray(fresh)
    broken[-8]^=1
    cases={}
    for name,frame,rc in (("fresh",fresh,0),("retired_tag",fresh,1),("bad_crc",broken,2)):
        second=out/(name+".input")
        log=out/(name+".log")
        old_payload=out/(name+".output")
        second.write_bytes(frame)
        cmd=[str(exe),"--binary-result","--codec","gzip","--second-gzip-input",str(second),"--second-readback"]
        if name=="retired_tag":
            cmd.append("--second-retired-tag-control")
        cmd.append(str(original_frame))
        run=subprocess.run(cmd,cwd=out,check=False,capture_output=True,timeout=90)
        log.write_bytes(run.stderr)
        old_payload.write_bytes(run.stdout)
        if (run.returncode,run.stdout)!=(rc,reference(original) if rc==0 else b""):
            raise RuntimeError(name+": unexpected original result or exit")
        lines=run.stderr.decode().splitlines()
        if len(lines)!=9:
            raise RuntimeError(name+": expected an extra readback receipt")
        totals=fields(lines[0],"DXA_COLD_KPAIR_SIM")
        second_lease=fields(lines[4],"DXA_COLD_KPAIR_SECOND_LEASE")
        second_import=fields(lines[5],"DXA_COLD_KPAIR_SECOND_IMPORT")
        readback=fields(lines[6],"DXA_COLD_KPAIR_SECOND_READBACK")
        original_payload=fields(lines[-1],"DXA_COLD_KPAIR_PAYLOAD")
        if original_payload["paid"]!="1" or second_lease["paid"]!="1" or second_import["lease_live"]!="1":
            raise RuntimeError(name+": earlier host result/lease did not independently pay")
        if (totals["write_closed"],totals["phy_writes"],totals["media_idle"],totals["timed_out"])!=("1","7","1","0"):
            raise RuntimeError(name+": unexpected PHY writer or lifecycle")
        if name=="fresh":
            expect={"accepted":"1","paid":"1","held":"11","status":"0","stock_paid":"3",
                    "corrected":"0","timeout":"0","tag":"64","epoch":second_import["epoch"],
                    "prepare_id":second_lease["prepare_id"],"rows":independent_rows.hex()}
            if readback!=expect or second_import["write_mask"]!="65535":
                raise RuntimeError("fresh: actual loaded rows or typed readback identity differ")
            if (totals["outcome"],totals["undrained"],totals["commands"],totals["host_paid"])!=("complete","0","18","11"):
                raise RuntimeError("fresh: exactly one additional command/receipt required")
        else:
            if any(value!=("0" if key!="rows" else "") for key,value in readback.items()):
                raise RuntimeError(name+": rejected import authorized a bank read")
            need=("protocol_fault","1","16","9") if rc==1 else ("device_failure","0","17","10")
            if (totals["outcome"],totals["undrained"],totals["commands"],totals["host_paid"])!=need:
                raise RuntimeError(name+": rejected input progressed or was misclassified")
        cases[name]=dict(input_sha256=h(second),status_sha256=h(log),payload_sha256=h(old_payload),
            readback=readback,second_import=second_import,second_lease=second_lease,counts=totals,
            original_payload=original_payload,exit_code=rc)
    (out/"receipt.json").write_text(json.dumps(dict(elf_sha256=h(exe),original_input_sha256=h(original_frame),
        cases=cases),sort_keys=True,indent=2)+"\n")
    print("P236_SECOND_READBACK_FILE_PASS rows=2 bytes=128 rejected_imports=2")


if __name__=="__main__":
    main()

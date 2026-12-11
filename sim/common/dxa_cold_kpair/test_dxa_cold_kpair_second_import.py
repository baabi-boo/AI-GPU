# SPDX-License-Identifier: Apache-2.0
"""Exercise the independently admitted second import, not a second compute job."""
import argparse
import gzip
import json
from pathlib import Path
import runpy
import subprocess


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    exe = args.binary.resolve(strict=True)
    out = args.output.resolve()
    home = Path(__file__).parent
    helper = runpy.run_path(str(home/"test_dxa_cold_kpair_sim.py"))
    raw = runpy.run_path(str(home/"test_dxa_cold_kpair_raw.py"))["cases_for"]
    reference = runpy.run_path(str(home/"test_dxa_cold_kpair_paid_result.py"))["reference"]
    sha, fields = helper["h"], helper["fields"]
    first, _ = raw("lz4")
    second = bytes(x ^ ((i*69+157)&255) for i,x in enumerate(first))
    if len(second) != 128 or second == first:
        raise ValueError("second decoded tile must differ from the original")
    fresh = gzip.compress(second,mtime=0)
    if len(fresh)>192:
        raise ValueError("second fixture exceeds the guarded boot window")
    damaged = bytearray(fresh)
    damaged[-8] ^= 1

    out.mkdir()
    first_file=out/"first.input"
    first_file.write_bytes(gzip.compress(first,mtime=0))
    cases={}
    for name,data,rc,accepted,receipt,status,acks,mask in (
        ("fresh",fresh,0,1,1,0,3,65535),
        ("retired_tag",fresh,1,0,0,0,0,0),
        ("bad_crc",bytes(damaged),2,1,1,1,0,0),
    ):
        inp=out/(name+".input")
        inp.write_bytes(data)
        cmd=[str(exe),"--binary-result","--codec","gzip","--second-gzip-input",str(inp)]
        if name=="retired_tag":
            cmd.append("--second-retired-tag-control")
        cmd.append(str(first_file))
        r=subprocess.run(cmd,check=False,capture_output=True,timeout=90,cwd=out)
        payload=out/(name+".output")
        log=out/(name+".log")
        payload.write_bytes(r.stdout)
        log.write_bytes(r.stderr)
        if (r.returncode,r.stdout)!=(rc,reference(first) if rc==0 else b""):
            raise RuntimeError(name+": initial result is wrong or an unexpected payload escaped")
        lines=r.stderr.decode().splitlines()
        if len(lines)!=8:
            raise RuntimeError(name+": unexpected receipt sequence")
        counts=fields(lines[0],"DXA_COLD_KPAIR_SIM")
        lease_close=fields(lines[1],"DXA_COLD_KPAIR_LEASE_CLOSE")
        source_close=fields(lines[2],"DXA_COLD_KPAIR_SOURCE_CLOSE")
        boot=fields(lines[3],"DXA_COLD_KPAIR_BOOT_REARM")
        lease=fields(lines[4],"DXA_COLD_KPAIR_SECOND_LEASE")
        proof=fields(lines[5],"DXA_COLD_KPAIR_SECOND_IMPORT")
        original_import=fields(lines[6],"DXA_COLD_KPAIR_IMPORT")
        original_payload=fields(lines[7],"DXA_COLD_KPAIR_PAYLOAD")
        if (lease_close["paid"],source_close["paid"],boot["paid"],lease["paid"],lease["live"],
                original_import["tmem_paid"],original_payload["paid"]) != ("1","1","1","1","1","3","1"):
            raise RuntimeError(name+": a prerequisite did not actually pay")
        if not (int(boot["boot_id"])==int(original_payload["epoch"])+1 and
                int(lease["prepare_id"])==int(lease_close["prepare_id"])+1):
            raise RuntimeError(name+": rearm reused an old identity")
        expected_epoch=boot["boot_id"] if receipt else "0"
        expected_tag=163 if receipt else 0
        expected_hold=11 if receipt else 0
        want={"accepted":str(accepted),"paid":str(receipt),"held":str(expected_hold),
              "epoch":expected_epoch,"tag":str(expected_tag),"status":str(status),
              "tmem_paid":str(acks),"write_mask":str(mask),"timeout":"0","lease_live":"1"}
        if proof!=want:
            raise RuntimeError(name+": wrong second import terminal/debt: "+repr(proof))
        want_counts=(("complete","0","64") if rc==0 else
                     ("device_failure","0","0") if rc==2 else ("protocol_fault","1","0"))
        if (counts["outcome"],counts["undrained"],counts["verified_bytes"])!=want_counts or (
                counts["timed_out"],counts["media_idle"],counts["phy_writes"],counts["write_closed"])!=("0","1","7","1"):
            raise RuntimeError(name+": unexpected lifecycle or destination side effect")
        if (counts["commands"],counts["host_paid"],counts["phy_reads"]) != (
                ("17","10","34") if accepted else ("16","9","13")):
            raise RuntimeError(name+": extra command/report or guard media re-entry")
        cases[name]=dict(input_sha256=sha(inp),status_sha256=sha(log),payload_sha256=sha(payload),
                         exit_code=rc,counts=counts,second_import=proof,first_payload=original_payload,
                         first_import=original_import,first_close=lease_close,source_close=source_close,
                         second_boot=boot,second_lease=lease)
    (out/"receipt.json").write_text(json.dumps(dict(elf_sha256=sha(exe),
        first_input_sha256=sha(first_file),cases=cases),sort_keys=True,indent=2)+"\n")
    print("P235_SECOND_IMPORT_FILE_PASS fresh=1 retired_tag_rejected=1 crc_failed=1")


if __name__=="__main__":
    main()


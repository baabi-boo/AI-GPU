# SPDX-License-Identifier: Apache-2.0
"""Check the additional actual stock lease after the second paid boot."""
import argparse
import gzip
import json
from pathlib import Path
import runpy
import subprocess
import zlib


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--binary",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    exe,out=args.binary.resolve(strict=True),args.output.resolve()
    home=Path(__file__).parent
    helper=runpy.run_path(str(home/"test_dxa_cold_kpair_sim.py"))
    raw=runpy.run_path(str(home/"test_dxa_cold_kpair_raw.py"))["cases_for"]
    independent=runpy.run_path(str(home/"test_dxa_cold_kpair_paid_result.py"))["reference"]
    sha,fields=helper["h"],helper["fields"]
    decoded,lz4=raw("lz4")
    _,snappy=raw("snappy")
    archive=gzip.compress(decoded,mtime=0)
    broken=bytearray(archive)
    broken[-8]^=1
    crc=f"{zlib.crc32(decoded):08x}"
    expected=independent(decoded)
    out.mkdir(parents=True)
    cases={}
    vectors=(("gzip","gzip",archive,0,13),("lz4","lz4",lz4["valid"],0,15),
             ("snappy","snappy",snappy["valid"],0,16),("gzip_crc","gzip",bytes(broken),2,0),
             ("lz4_crc","lz4",lz4["modified"],2,0),("snappy_short","snappy",snappy["truncated"],2,0))
    for name,codec,data,rc,paid_reads in vectors:
        src=out/(name+".input")
        dst=out/(name+".output")
        status=out/(name+".log")
        src.write_bytes(data)
        command=[str(exe),"--codec",codec,"--binary-result"]
        if codec!="gzip":
            command+=["--expected-crc32",crc]
        run=subprocess.run((*command,str(src)),cwd=out,check=False,capture_output=True,timeout=90)
        dst.write_bytes(run.stdout)
        status.write_bytes(run.stderr)
        if (run.returncode,run.stdout)!=(rc,expected if rc==0 else b""):
            raise RuntimeError(name+": original job payload or exit changed")
        lines=run.stderr.decode().splitlines()
        count=fields(lines[0],"DXA_COLD_KPAIR_SIM")
        lease=fields(lines[1],"DXA_COLD_KPAIR_LEASE_CLOSE")
        source=fields(lines[2],"DXA_COLD_KPAIR_SOURCE_CLOSE")
        boot=fields(lines[3],"DXA_COLD_KPAIR_BOOT_REARM")
        second=fields(lines[4],"DXA_COLD_KPAIR_SECOND_LEASE")
        original=fields(lines[-1],"DXA_COLD_KPAIR_PAYLOAD")
        if (count["media_idle"],count["timed_out"],count["undrained"])!=("1","0","0"):
            raise RuntimeError(name+": undrained or timed-out transport")
        if rc==0:
            if (boot["accepted"],boot["paid"],boot["held"],boot["committed"],boot["verified"],boot["timeout"])!=(
                    "1","1","11","3","3","0"):
                raise RuntimeError(name+": new image did not independently pay after hold")
            if boot["raw_paid"]!="1" or boot["raw_boot_id"]!=boot["boot_id"] or boot["early_blocked"]!="12":
                raise RuntimeError(name+": inherited boot rearm payment/early exclusion changed")
            if int(boot["boot_id"])!=int(source["boot_id"])+1 or source["epoch"]!=original["epoch"]:
                raise RuntimeError(name+": rearm boot identity did not increment the retired source")
            if (count["commands"],count["host_paid"],count["phy_writes"],count["phy_reads"],
                    count["phy_paid"],count["verified_bytes"],count["write_closed"])!=(
                    "16","9","7",str(paid_reads),str(7+paid_reads),"64","1"):
                raise RuntimeError(name+": incorrect additional image traffic, or original job reported twice")
            if (lease["paid"],lease["status"],lease["stock_seen"],source["paid"],source["held"],
                    source["lease_boundary_live"],original["paid"])!=("1","0","3","1","11","1","1"):
                raise RuntimeError(name+": older paid lifecycle phases were skipped")
            if (second["paid"],second["live"],second["held"],second["status"],second["stock_seen"],
                    second["alloc"],second["query"],second["timeout"])!=("1","1","11","0","3","0","0","0"):
                raise RuntimeError(name+": second stock ALLOC/QUERY did not pay and go live")
            if second["raw_paid"]!="1" or second["raw_prepare_id"]!=second["prepare_id"]:
                raise RuntimeError(name+": confirmed telemetry does not preserve actual stock payment")
            if int(second["prepare_id"])!=int(lease["prepare_id"])+1:
                raise RuntimeError(name+": new stock cookie did not advance the original lease")
        elif any(v!="0" for record in (boot,source,second) for v in record.values()) or lease["paid"]!="0":
            raise RuntimeError(name+": failed input advanced source, boot or second lease")
        cases[name]=dict(input_sha256=sha(src),payload_sha256=sha(dst),status_sha256=sha(status),
                         counters=count,lease=lease,source=source,boot=boot,second_lease=second,original=original)
    (out/"receipt.json").write_text(json.dumps(dict(elf_sha256=sha(exe),cases=cases),sort_keys=True,indent=2)+"\n")
    print("P231_SECOND_STOCK_LEASE_FILE_PASS successful_leases=3 rejected_inputs=3")


if __name__=="__main__":
    main()

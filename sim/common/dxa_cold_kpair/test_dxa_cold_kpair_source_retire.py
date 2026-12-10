# SPDX-License-Identifier: Apache-2.0
"""Check the separate logical source retirement after the paid stock lease."""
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
    d=Path(__file__).parent
    helper=runpy.run_path(str(d/"test_dxa_cold_kpair_sim.py"))
    get=runpy.run_path(str(d/"test_dxa_cold_kpair_raw.py"))["cases_for"]
    reference=runpy.run_path(str(d/"test_dxa_cold_kpair_paid_result.py"))["reference"]
    sha,fields=helper["h"],helper["fields"]
    decoded,lz4=get("lz4")
    _,snappy=get("snappy")
    wrapped=gzip.compress(decoded,mtime=0)
    broken=bytearray(wrapped);broken[-8]^=1
    crc=f"{zlib.crc32(decoded):08x}"
    expected=reference(decoded)
    out.mkdir(parents=True)
    cases={}
    for name,codec,encoded,rc in (("gzip","gzip",wrapped,0),("lz4","lz4",lz4["valid"],0),
                                 ("snappy","snappy",snappy["valid"],0),("gzip_crc","gzip",bytes(broken),2),
                                 ("lz4_crc","lz4",lz4["modified"],2),("snappy_short","snappy",snappy["truncated"],2)):
        source=out/(name+".input")
        source.write_bytes(encoded)
        cmd=[str(exe),"--codec",codec,"--binary-result"]
        if codec!="gzip":
            cmd.extend(("--expected-crc32",crc))
        ran=subprocess.run((*cmd,str(source)),cwd=out,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                           check=False,timeout=90)
        status=out/(name+".log"); data=out/(name+".output")
        status.write_bytes(ran.stderr);data.write_bytes(ran.stdout)
        if (ran.returncode,ran.stdout)!=(rc,expected if rc==0 else b""):
            raise RuntimeError(name+": wrong return code or reference result")
        lines=ran.stderr.decode().splitlines()
        counters=fields(lines[0],"DXA_COLD_KPAIR_SIM")
        close=fields(lines[1],"DXA_COLD_KPAIR_LEASE_CLOSE")
        source_close=fields(lines[2],"DXA_COLD_KPAIR_SOURCE_CLOSE")
        imp=fields(lines[3],"DXA_COLD_KPAIR_IMPORT")
        payload=fields(lines[-1],"DXA_COLD_KPAIR_PAYLOAD")
        if (counters["undrained"],counters["timed_out"],counters["media_idle"])!=("0","0","1"):
            raise RuntimeError(name+": transport did not finish cleanly")
        if (close["boundary_live"],close["early_departure"],close["close_timeout"])!=("1","0","0"):
            raise RuntimeError(name+": original lease did not remain live through the terminal boundary")
        if (source_close["early_departure"],source_close["timeout"])!=("0","0"):
            raise RuntimeError(name+": source-retirement protocol reported an unexpected fault")
        if rc==0:
            if (source_close["paid"],source_close["held"],source_close["lease_boundary_live"])!=("1","11","1"):
                raise RuntimeError(name+": source claim did not stay live until the stock close paid")
            if not int(source_close["boot_id"]) or source_close["epoch"]!=close["epoch"]:
                raise RuntimeError(name+": separate source receipt lacks the original scope")
            if close["live_payload_samples"]!="12":
                raise RuntimeError(name+": the lease was not live for every original payload hold and payment")
            if (close["paid"],close["held"],close["status"],close["stock_seen"])!=("1","11","0","3"):
                raise RuntimeError(name+": real typed stock lease close did not pay")
            if not int(close["prepare_id"]) or close["epoch"]!=payload["epoch"] or close["descriptor"]!=payload["descriptor"]:
                raise RuntimeError(name+": stock close did not carry the original completed job")
            if (payload["paid"],payload["held"],counters["commands"],counters["verified_bytes"],
                counters["write_closed"],imp["tmem_paid"])!=("1","11","10","64","1","3"):
                raise RuntimeError(name+": loss of the prior stock file product outcome")
        elif (any(close[k]!="0" for k in ("paid","held","prepare_id","epoch","descriptor","status","stock_seen",
                                         "live_payload_samples"))
              or payload["paid"]!="0" or imp["tmem_paid"]!="0"):
            raise RuntimeError(name+": a rejected import published fresh release or data")
        if rc!=0 and any(v!="0" for v in source_close.values()):
            raise RuntimeError(name+": failed import produced a source retirement")
        cases[name]={"input_sha256":sha(source),"payload_sha256":sha(data),"status_sha256":sha(status),
                     "close":close,"source_close":source_close,"counters":counters,"payload":payload}
    (out/"receipt.json").write_text(json.dumps({"elf_sha256":sha(exe),"cases":cases},sort_keys=True,indent=2)+"\n")
    print("P228_PAID_COLD_SOURCE_CLOSE_FILE_PASS successful_receipts=3 rejected_inputs=3")


if __name__=="__main__":
    main()

#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Replay three explicitly selected profiles using one mounted binary."""
import argparse
import gzip
import json
from pathlib import Path
import runpy
import subprocess
import zlib


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    binary,out=tuple(Path.resolve(p) for p in (args.binary,args.output))
    d=Path(__file__).parent
    helper=runpy.run_path(str(d/"test_dxa_cold_kpair_sim.py"))
    cases_for=runpy.run_path(str(d/"test_dxa_cold_kpair_raw.py"))["cases_for"]
    reference=runpy.run_path(str(d/"test_dxa_cold_kpair_paid_result.py"))["reference"]
    sha,fields=helper["h"],helper["fields"]
    body,lz4=cases_for("lz4")
    _,snappy=cases_for("snappy")
    chk=f"{zlib.crc32(body):08x}"
    gold=reference(body)
    out.mkdir(parents=True,exist_ok=False)
    gzip_file=gzip.compress(body,mtime=0)
    bad_gzip=bytearray(gzip_file)
    bad_gzip[-8]^=1
    cases=(("gzip","gzip",gzip_file,0),
           ("gzip_crc","gzip",bytes(bad_gzip),2),
           ("lz4","lz4",lz4["valid"],0),
           ("snappy","snappy",snappy["valid"],0),
           ("lz4_crc","lz4",lz4["modified"],2),
           ("snappy_truncated","snappy",snappy["truncated"],2))
    record={}
    for name,codec,encoded,code in cases:
        inp,stdout,log=(out/(name+suffix) for suffix in (".input",".result",".log"))
        inp.write_bytes(encoded)
        argv=[str(binary),"--codec",codec,"--binary-result"]
        if codec!="gzip": argv.extend(("--expected-crc32",chk))
        result=subprocess.run((*argv,str(inp)),cwd=out,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              check=False,timeout=90)
        stdout.write_bytes(result.stdout)
        log.write_bytes(result.stderr)
        if (result.returncode,result.stdout)!=(code,gold if code==0 else b""):
            raise RuntimeError(name+": wrong device result or independent payload")
        lines=result.stderr.decode().splitlines()
        counters=fields(lines[0],"DXA_COLD_KPAIR_SIM")
        imported=fields(lines[1],"DXA_COLD_KPAIR_IMPORT")
        payload=fields(lines[-1],"DXA_COLD_KPAIR_PAYLOAD")
        if codec=="gzip":
            if len(lines)!=3:
                raise RuntimeError("gzip output mislabeled as a raw codec terminal")
            raw=None
        else:
            raw=fields(lines[2],"DXA_COLD_KPAIR_RAW")
            if raw["codec"]!=codec or raw["codec_paid"]!="1" or raw["decoder_paid"]!="1":
                raise RuntimeError(name+": chosen raw profile did not supply its scoped terminal")
        if (counters["timed_out"],counters["undrained"],counters["media_idle"])!=("0","0","1"):
            raise RuntimeError(name+": modeled guard or media did not drain cleanly")
        tensor=(imported["tmem_paid"],imported["rows"])
        close=(counters["write_closed"],counters["verify_held"],counters["verified_bytes"])
        if code==0:
            if ((payload["paid"],payload["held"],imported["status"],counters["commands"])!=("1","11","0","10")
                    or tensor!=("3","3") or close!=("1","11","64")):
                raise RuntimeError(name+": no actual paid result after stock TMEM and window close")
            if raw and (raw["codec_status"]!="0" or raw["decoder_status"]!="0"):
                raise RuntimeError(name+": valid raw block did not pay both clean statuses")
        elif ((payload["paid"],payload["held"],imported["status"],counters["commands"])!=("0","0","1","6")
              or tensor!=("0","0") or close!=("0","0","0")):
            raise RuntimeError(name+": failed job progressed to tensor execution or disclosed data")
        elif name=="gzip_crc" and imported["gzip_status"]!="5":
            raise RuntimeError("gzip CRC rejection lost its original wrapped-codec status")
        elif name=="lz4_crc" and (raw["codec_status"],raw["decoder_status"])!=("4","0"):
            raise RuntimeError("LZ4 CRC-only denial lost inner syntax-success distinction")
        elif name=="snappy_truncated" and (raw["codec_status"]!="2" or raw["decoder_status"]=="0"):
            raise RuntimeError("Snappy truncation lost the actual decoder failure")
        record[name]={"input_sha256":sha(inp),"output_sha256":sha(stdout),"status_sha256":sha(log),
                      "exit_code":result.returncode,"counters":counters,"raw":raw,
                      "import":imported,"payload":payload}
    invalid_cli={
        "reserved_codec":("--codec","reserved"),
        "raw_missing_crc":("--codec","lz4"),
        "gzip_extra_crc":("--codec","gzip","--expected-crc32",chk),
        "duplicate_selection":("--codec","gzip","--codec","gzip"),
    }
    pre_model={}
    for name,options in invalid_cli.items():
        attempt=subprocess.run((str(binary),*options,str(out/"gzip.input")),cwd=out,
                               stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False,timeout=90)
        log=out/(name+".log")
        log.write_bytes(attempt.stderr)
        if attempt.returncode!=1 or attempt.stdout or b"DXA_COLD_KPAIR_SIM " in attempt.stderr:
            raise RuntimeError(name+": invalid CLI invocation entered the model")
        pre_model[name]={"exit_code":attempt.returncode,"stderr_sha256":sha(log)}
    (out/"receipt.json").write_text(json.dumps({"elf_sha256":sha(binary),"cases":record,
        "invalid_cli_invocations":pre_model},sort_keys=True,indent=2)+"\n")
    print("P224_SELECTABLE_CODEC_FILE_PASS success_profiles=3 rejected_blocks=3 invalid_cli=4")


if __name__=="__main__":
    main()

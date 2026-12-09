#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check an actual raw LZ4 or Snappy tile run with independently computed CRC."""
import argparse
import json
from pathlib import Path
import runpy
import subprocess
import zlib


def cases_for(codec):
    group=bytes([0xec,0x03,0xd8,0x27])
    trailer=bytes([0x8f,0xee,0x11,0x91,0x1a,0x24,0x6a,0x03])
    plain=group*30+trailer
    tail=group*8+trailer
    if codec=="lz4":
        # Four literals, 84 matched bytes at distance four, then 40 now
        # literal bytes. The file crosses the first guarded input word.
        good=b"\x4f"+group+b"\x04\x00\x41\xf0\x19"+tail
    else:
        # 128-byte varint, four literals, length-64 and length-20
        # COPY_2 commands at distance four, then 40 literals.
        good=b"\x80\x01\x0c"+group+b"\xfe\x04\x00\x4e\x04\x00\x9c"+tail
    if len(good)-1<=0x280-0x25f:
        raise ValueError("each file case must cross the first guarded source-word boundary")
    bad=good[:-1]+bytes([good[-1]^1])
    return plain,{"valid":good,"modified":bad,"truncated":good[:-1]}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codec",choices=("lz4","snappy"),required=True)
    for role in ("binary","output"):
        parser.add_argument("--"+role,type=Path,required=True)
    a=parser.parse_args()
    binary,out=map(Path.resolve,(a.binary,a.output))
    helper=runpy.run_path(str(Path(__file__).with_name("test_dxa_cold_kpair_sim.py")))
    reference=runpy.run_path(str(Path(__file__).with_name("test_dxa_cold_kpair_paid_result.py")))["reference"]
    sha,fields=helper["h"],helper["fields"]
    plain,cases=cases_for(a.codec)
    check=f"{zlib.crc32(plain):08x}"
    gold=reference(plain)
    out.mkdir(parents=True,exist_ok=False)
    results={}
    for name,encoded in cases.items():
        trial=out/(name+".raw")
        trial.write_bytes(encoded)
        call=subprocess.run((str(binary),"--expected-crc32",check,"--binary-result",str(trial)),
                            cwd=out,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False,timeout=90)
        result,log=out/(name+".bin"),out/(name+".log")
        result.write_bytes(call.stdout)
        log.write_bytes(call.stderr)
        good=name=="valid"
        if (call.returncode,call.stdout)!=((0,gold) if good else (2,b"")):
            raise RuntimeError(name+": exact device status or independent result bytes changed")
        main_status,import_status,raw_status,payload=call.stderr.decode().splitlines()
        status=fields(main_status,"DXA_COLD_KPAIR_SIM")
        imported=fields(import_status,"DXA_COLD_KPAIR_IMPORT")
        raw=fields(raw_status,"DXA_COLD_KPAIR_RAW")
        packet=fields(payload,"DXA_COLD_KPAIR_PAYLOAD")
        if raw["codec"]!=a.codec or raw["codec_paid"]!="1" or raw["decoder_paid"]!="1":
            raise RuntimeError(name+": missing actual typed raw codec and decoder payment")
        if good:
            if not (status["write_closed"]=="1" and packet["paid"]=="1" and packet["held"]=="11"
                    and raw["codec_status"]=="0" and raw["decoder_status"]=="0"
                    and imported["gzip_status"]=="0" and imported["tmem_paid"]=="3"):
                raise RuntimeError("checked source did not publish both stock tensor rows and a paid result")
        else:
            if not (status["commands"]=="6" and status["verified_bytes"]=="0" and packet["paid"]=="0"
                    and imported["tmem_paid"]=="0" and imported["rows"]=="0" and imported["gzip_status"]=="0"):
                raise RuntimeError(name+": failed checked record leaked tensor work")
            if name=="modified" and (raw["codec_status"],raw["decoder_status"])!=("4","0"):
                raise RuntimeError("CRC-only rejection did not preserve the actual successful raw terminal")
            if name=="truncated" and (raw["codec_status"]!="2" or raw["decoder_status"]=="0"):
                raise RuntimeError("truncated input did not retain the actual raw decode failure")
        results[name]={"input_sha256":sha(trial),"payload_sha256":sha(result),"stdout_bytes":len(call.stdout),
                       "log_sha256":sha(log),"exit_code":call.returncode,"status":status,
                       "import":imported,"raw":raw,"packet":packet}
    (out/"receipt.json").write_text(json.dumps({"codec":a.codec,"elf_sha256":sha(binary),
                                               "expected_decoded_crc32":check,"cases":results},
                                               indent=2,sort_keys=True)+"\n")
    print("P223_CHECKED_RAW_FILE_PASS codec="+a.codec+" valid_words=16 rejected_cases=2")


if __name__=="__main__":
    main()

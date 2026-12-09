#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Use one file and the same actual RTL model to pay either output slot."""
import argparse
import gzip
import json
from pathlib import Path
import runpy
import subprocess


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for role in ("binary","clean-proof","output"):
        parser.add_argument("--"+role,type=Path,required=True)
    a=parser.parse_args()
    binary,proof,out=map(Path.resolve,(a.binary,a.clean_proof,a.output))
    base=Path(__file__).parent
    helper=runpy.run_path(str(base/"test_dxa_cold_kpair_sim.py"))
    reference=runpy.run_path(str(base/"test_dxa_cold_kpair_paid_result.py"))["reference"]
    sha,fields=helper["h"],helper["fields"]
    cert=json.loads((proof/"receipt.json").read_bytes())
    frame=proof/"valid.gz"
    if sha(binary)!=cert["elf_sha256"] or sha(frame)!=cert["cases"]["valid"]["input_sha256"]:
        raise ValueError("destination proof requires the identical known-good source and binary")
    gold=reference(gzip.decompress(frame.read_bytes()))
    out.mkdir(parents=True,exist_ok=False)
    results={}
    for name,index,failed in (("primary",1,False),("secondary",2,False),("secondary_failed",2,True)):
        cmd=[str(binary),"--binary-result","--slot-audit"]
        if index==2: cmd.append("--destination-secondary")
        if failed: cmd.append("--fail-destination-write")
        cmd.append(str(frame))
        r=subprocess.run(cmd,cwd=out,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                         check=False,timeout=90)
        data,trace=out/(name+".bin"),out/(name+".log")
        data.write_bytes(r.stdout); trace.write_bytes(r.stderr)
        if (r.returncode,r.stdout)!=((2,b"") if failed else (0,gold)):
            raise RuntimeError(name+": qualified bytes or device result changed")
        lines=r.stderr.decode().splitlines()
        stock=fields(lines[0],"DXA_COLD_KPAIR_SIM")
        payload=fields(lines[-1],"DXA_COLD_KPAIR_PAYLOAD")
        scopes={}
        change=None
        for line in lines[1:-1]:
            if line.startswith("DXA_COLD_KPAIR_SELECTOR "):
                if change is not None:
                    raise ValueError("duplicate physical-slot steering proof")
                change=int(fields(line,"DXA_COLD_KPAIR_SELECTOR")["inactive_changed"])
            if line.startswith("DXA_COLD_KPAIR_SLOT "):
                traffic=fields(line,"DXA_COLD_KPAIR_SLOT")
                k=int(traffic.pop("index"))
                if k in scopes:
                    raise ValueError("duplicate output window receipt")
                scopes[k]={key:int(v) for key,v in traffic.items()}
        if change is None or (change==0)!=(index==1):
            raise RuntimeError(name+": inactive selector behavior was not observed")
        if set(scopes)!={1,2} or any(scopes[3-index].values()):
            raise RuntimeError(name+": there was traffic to the unselected window")
        expected=dict(accepted_reads=0 if failed else 1,accepted_writes=1,
                      paid_reads=0 if failed else 1,paid_writes=1,
                      committed_writes=0 if failed else 1,paid_errors=1 if failed else 0)
        if scopes[index]!=expected or stock["write_closed"]!="1":
            raise RuntimeError(name+": did not pay exact selected-window traffic and authentic close")
        # The two aligned words differ only in the low lane bit of the
        # real two-lane PHY decoder. A successful payload must echo that scope.
        address=(0x300 if index==1 else 0x340)
        if failed:
            if any(int(v) for v in payload.values()):
                raise RuntimeError("failed selected-window write disclosed a payload")
        elif payload["dst"]!=str(address) or payload["paid"]!="1":
            raise RuntimeError(name+": wrong guarded destination on the only paid payload")
        results[name]={"modeled_output_lane":index-1,"destination":address,
                       "window_traffic":scopes,"inactive_changed_samples":change,"exit_code":r.returncode,
                       "payload_bytes":len(r.stdout),"payload_sha256":sha(data),
                       "status_sha256":sha(trace),"scoped_payload":payload,"stock":stock}
    (out/"receipt.json").write_text(json.dumps({"elf_sha256":sha(binary),"input_sha256":sha(frame),
                                               "cases":results},sort_keys=True,indent=2)+"\n")
    print("P222_RESULT_DESTINATIONS_FILE_PASS lanes=2 valid_cases=2 failed_cases=1")


if __name__=="__main__":
    main()

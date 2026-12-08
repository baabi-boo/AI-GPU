#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Select optional clean reader release over the exact upper P2 transport."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

MESH="VX_p2_upper_clean_mesh_channel"
MESH2="VX_p2_upper_clean_release_mesh_channel"
SOC="VX_p2_upper_clean_guarded_rs_soc_top"
SOC2="VX_p2_upper_clean_release_guarded_rs_soc_top"
SLICES="VX_p2_upper_clean_rs_slices_top"
SLICES2="VX_p2_upper_clean_release_rs_slices_top"
BOARD="tb_p2_upper_clean_guarded_rs_soc_top"
BOARD2="tb_p2_upper_clean_release_guarded_rs_soc_top"

PINS={
    MESH:"163290e38086a24f1494fdd9a641e909eda227920649fe599b5224a8ccd640b0",
    SOC:"1777e349a144f838727e8012c8ebdd57de752b1bf18e4f02031cb540a158a7a2",
    SLICES:"255d017706ebaad6088f7461f7c915521a09f003449715bf8b7f0c51585996b5",
    BOARD:"bc7f9f8edefff154664208c39e6c162f4df49505caa6f0269ff3ba217aa70134",
}
SPEC={
    MESH:(MESH2,(
        ("module "+MESH+" import","module "+MESH2+" import"),
        ("// The optional host side permits only clean upper GETS in a mounted",
         "// The optional host side permits only clean upper GETS and PUTS in a mounted"),
        ("    VX_p2_upper_clean_core_guard u_admission (","    VX_p2_upper_clean_release_core_guard u_admission ("),
        ("request_paid |-> slice_req[s].op == COH_REQ_GETS && !slice_req[s].src_die",
         "request_paid |-> slice_req[s].op inside {COH_REQ_GETS, COH_REQ_PUTS} && !slice_req[s].src_die"),
    )),
    SOC:(SOC2,(
        ("module "+SOC+" import","module "+SOC2+" import"),
        ("// Optional real upper GETS from either physical core ingress, through",
         "// Optional real upper clean reads/releases from either physical core, through"),
        ("    "+MESH+" u_transport (","    "+MESH2+" u_transport ("),
        ("    "+SLICES+" u_coherent_slices (","    "+SLICES2+" u_coherent_slices ("),
    )),
    SLICES:(SLICES2,(
        ("module "+SLICES+" import","module "+SLICES2+" import"),
        ("        VX_l2_coh_upper_clean_typed_slice_top #(","        VX_l2_coh_upper_clean_release_typed_slice_top #("),
    )),
    BOARD:(BOARD2,(
        ("module "+BOARD+" (","module "+BOARD2+" ("),
        ("    "+SOC+" u_dut (","    "+SOC2+" u_dut ("),
    )),
}

def replace(s,a,b):
    if s.count(a)!=1:
        raise ValueError(f"nonunique original P129 wiring {a!r}")
    return s.replace(a,b,1)

def project(role,data):
    if sha256(data).hexdigest()!=PINS[role]:
        raise ValueError("not exact P129 source role")
    name,edits=SPEC[role]
    source=data.decode("utf-8")
    out=source
    for a,b in edits:
        out=replace(out,a,b)
    inv=out
    for a,b in reversed(edits):
        inv=replace(inv,b,a)
    if inv!=source:
        raise ValueError("can't reverse clean reader release composition")
    return name,out.encode("utf-8"),len(edits)

if __name__=="__main__":
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    for n in ("mesh","soc","slices","board","out-dir"):
        p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args()
    data={}
    stamps={}
    for role,path in ((MESH,a.mesh),(SOC,a.soc),(SLICES,a.slices),(BOARD,a.board)):
        if path.name!=role+".sv":
            raise ValueError("original input role basename changed")
        name,b,sites=project(role,path.read_bytes())
        data[name]=b
        stamps[role]={"name":name,"source":PINS[role],"sha256":sha256(b).hexdigest(),"sites":sites}
    a.out_dir.mkdir()
    for name,b in data.items():
        with (a.out_dir/(name+".sv")).open("xb") as f:
            f.write(b)
    print(json.dumps(stamps,sort_keys=True))

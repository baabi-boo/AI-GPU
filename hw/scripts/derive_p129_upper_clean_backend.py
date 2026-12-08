#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Mount only the projected upper clean SLC behind the existing backing path."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

OLD = "VX_p2_typed_coherent_rs_slice_top"
NEW = "VX_p2_upper_clean_rs_slices_top"
BACKING_OLD = "VX_p2_typed_rs_storage_backend_top"
BACKING_NEW = "VX_p2_upper_clean_rs_storage_backend"
LANE_OLD = "VX_l2_coherent_typed_storage_lane"
LANE_NEW = "VX_l2_upper_clean_typed_storage_lane"
PINS = {
    OLD:"9f438bc9caa0491af1248deff781aecc99d3e19a2e1e9e96cc0c4144a5e5573a",
    BACKING_OLD:"b5e588a50f060c930425588f615c914f57fb919614e872da393466ccaed8d289",
    LANE_OLD:"d4614f5fcddcb2493129e8bbdbcf2f8937124a8f9ec375d488fa4e276ce26690",
}
OLD_COMMENT = (
    "// Opt-in local two-slice coherent interface to the typed RS storage backend.\n"
    "// No mesh, dual-die, snoop service, upper coherent requests, or default P2\n"
    "// routing is selected here. The projected slice keeps stock directory,\n"
    "// order and sharer authority; the backend keeps the actual data and media\n"
    "// ownership behind its typed storage settlement channel.\n"
)
NEW_COMMENT = (
    "// Opt-in upper clean typed slice mount behind the real P2 mesh.\n"
    "// These two local slices have no dirty/coherent lower-sector or snoop\n"
    "// service. Their original directory/order and modeled RS storage paths\n"
    "// are unchanged except exact upper GETS and genuine UE response coding.\n"
)
EDITS = {
    OLD:(NEW, (
        (OLD_COMMENT, NEW_COMMENT),
        ("module "+OLD+" import", "module "+NEW+" import"),
        ("        VX_l2_coh_paired_sector_typed_slice_top #(",
         "        VX_l2_coh_upper_clean_typed_slice_top #("),
        ("    "+BACKING_OLD+" u_storage (", "    "+BACKING_NEW+" u_storage ("),
    )),
    BACKING_OLD:(BACKING_NEW, (
        ("module "+BACKING_OLD+" import", "module "+BACKING_NEW+" import"),
        ("        "+LANE_OLD+" #(", "        "+LANE_NEW+" #("),
    )),
    LANE_OLD:(LANE_NEW, (
        ("module "+LANE_OLD+" ", "module "+LANE_NEW+" "),
        ("localparam logic [1:0] LOWER_MASK = 2'b01;", "localparam logic [1:0] UPPER_MASK = 2'b10;"),
        ("wire command_is_defined = cmd_op == COH_REQ_GETS || cmd_op == COH_REQ_GETM || cmd_op == COH_REQ_PUTM;",
         "wire command_is_defined = cmd_op == COH_REQ_GETS;"),
        ("&& cmd_sector_mask == LOWER_MASK;", "&& cmd_sector_mask == UPPER_MASK && cmd_data == '0 && !cmd_putm_authorized;"),
        ("wire address_ok = cmd_addr[6:0] == 7'd0", "wire address_ok = cmd_addr[6:0] == 7'h40"),
    )),
}

def exact(s,a,b):
    if s.count(a)!=1:
        raise ValueError(f"nonunique backend anchor: {a!r}")
    return s.replace(a,b,1)

def project(role,bits):
    if sha256(bits).hexdigest()!=PINS[role]:
        raise ValueError("not exact verified P118 typed backend role")
    name,edits=EDITS[role]
    a=bits.decode("utf-8")
    c=a
    for x,y in edits:
        c=exact(c,x,y)
    inv=c
    for x,y in reversed(edits):
        inv=exact(inv,y,x)
    if inv!=a:
        raise ValueError("exact earlier wiring not restored")
    return name,c.encode("utf-8"),len(edits)

if __name__=="__main__":
    parser=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    parser.add_argument("--slices",type=Path,required=True)
    parser.add_argument("--backend",type=Path,required=True)
    parser.add_argument("--lane",type=Path,required=True)
    parser.add_argument("--out-dir",type=Path,required=True)
    a=parser.parse_args()
    files={OLD:a.slices,BACKING_OLD:a.backend,LANE_OLD:a.lane}
    planned={}
    receipt={}
    for role,path in files.items():
        if path.name!=role+".sv":
            raise ValueError("wrong scoped backend role")
        module,result,count=project(role,path.read_bytes())
        planned[module]=result
        receipt[role]={"input":PINS[role],"generated":module,"output":sha256(result).hexdigest(),"inverse_sites":count}
    a.out_dir.mkdir(exist_ok=False)
    for name,result in planned.items():
        with (a.out_dir/(name+".sv")).open("xb") as f:
            f.write(result)
    print(json.dumps(receipt,sort_keys=True))

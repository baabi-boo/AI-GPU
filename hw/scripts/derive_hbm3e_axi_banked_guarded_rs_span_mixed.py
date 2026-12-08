#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Private optional single-port wrapper around exact, unchanged P94."""
from pathlib import Path
from hashlib import sha256
import argparse,json,re,sys
if not __debug__:
    raise RuntimeError("exact projection checks require assertions")
P94="VX_hbm3e_axi_banked_guarded_rs_span_u64_top"
P107="VX_hbm3e_axi_banked_guarded_rs_span_mixed_top"
LEAF="VX_hbm3e_axi_mixed_profile_dispatch"
SOURCE="a021a6d8350e6ae627c89c1e20472fdaa4c9a4279ece14c4e4a5e40d5e4d9eb1"
OWNER="f8c941580c778e384f5d10c88b11622275be0eeac2de2c672da2dc7a1c903ca9"

PORT=re.compile(r"\s*(input|output)\s+(?:wire|logic)\s*((?:\[[^\]\n]+\]\s*)*)\s+(\w+)\s*((?:\[[^\]\n]+\]\s*)*),?")
# Port figures are taken from the exact old declaration, never inferred from a C++ test.
QUALIFIED={
"awvalid","awready","awaddr","awid","awlen","awsize","awburst","awlock",
"wvalid","wready","wdata","wstrb","wlast","bvalid","bready","bid","bresp",
"arvalid","arready","araddr","arid","arlen","arsize","arburst","arlock",
"rvalid","rready","rid","rdata","rlast","rresp",
}
BROADCAST={"awaddr","awid","awlen","awsize","awburst","awlock","wdata","wstrb",
           "wlast","araddr","arid","arlen","arsize","arburst","arlock"}
STATUS={"write_owned","write_profile","read_owned","dispatch_protocol_fault"}
def capture(raw):
    a=raw.index(") (\n")
    b=raw.index("\n);",a)
    header=raw[:b]
    ports={}
    for line in raw[a+3:b].splitlines():
        if not line.strip() or line.lstrip().startswith("//"):continue
        m=PORT.fullmatch(line)
        if not m:raise ValueError(f"unrecognized exact port declaration {line!r}")
        direction,packed,name,unpacked=m.groups()
        assert name not in ports
        ports[name]=(direction,"".join(packed.split()),"".join(unpacked.split()))
    return header,ports
def wrapper(old,leaf):
    before,p=capture(old); _,q=capture(leaf)
    for prefix in ("s_","s64_"):
        assert {x.removeprefix(prefix) for x in p if x.startswith(prefix)}==QUALIFIED
    assert {x.removeprefix("m_") for x in q if x.startswith("m_")}==QUALIFIED
    status="    output wire write_owned,\n    output wire write_profile,\n    output wire [2:0] read_owned,\n    output wire dispatch_protocol_fault,\n\n"
    a=before.index("    // Independent, naturally aligned 64-bit host port.")
    b=before.index("    output wire scalar_protocol_fault,",a)
    old_scalar=before[a:b]
    h=before.replace(old_scalar,status,1)
    edits=(
       ("module "+P94+" #(","module "+P107+" #("),
       ("    localparam integer ADDR_BITS = 26,\n",""),
       ("    localparam integer GUARD_TAG_BITS = 8,\n",""),
    )
    for x,y in edits:
        assert h.count(x)==1
        h=h.replace(x,y,1)
    comments=h[:h.index("module ")]
    h=h.replace(comments,'''// SPDX-License-Identifier: Apache-2.0
//
// Optional mixed-profile ingress. The original P94 bulk and scalar
// endpoints are unchanged and connected as separate private ports.
// Only existing validators decide address/length errors; no new sizes.
// One serialized write ownership and full cross-profile read reservation.
''',1)
    # Recover the declared old public header exactly.
    rev=h.replace(h[:h.index("module ")],comments,1).replace(status,old_scalar,1)
    rev=rev.replace("module "+P107+" #(","module "+P94+" #(",1)
    rev=rev.replace("    localparam integer DATA_BITS = 512,\n",
                    "    localparam integer ADDR_BITS = 26,\n    localparam integer GUARD_TAG_BITS = 8,\n    localparam integer DATA_BITS = 512,\n",1)
    assert rev==before
    _,visible=capture(h+"\n);")
    assert set(visible)=={name for name in p if not name.startswith("s64_")}|STATUS
    axes=[]
    for name,(_,width,arr) in q.items():
        if not name.startswith("m_"):continue
        assert not arr and name[2:] in QUALIFIED
        axes.append("    wire "+(width+" " if width else "")+name+";\n")
    dispatch=[]
    for name in q:
        assert name in visible or name.startswith("m_")
        dispatch.append("        ."+name)
    connects=[]
    for name in p:
        if name.startswith(("s_","s64_")):
            is_scalar=name.startswith("s64_")
            field=name.split("_",1)[1]
            downstream="m_"+field+(f"[{int(is_scalar)}]" if field not in BROADCAST else "")
            connects.append(f"        .{name}({downstream})")
        else:
            assert name in visible
            connects.append("        ."+name)
    return (
      h+"\n);\n"+"".join(axes)+"\n    "+LEAF+" #(\n"
      "        .AXI_ADDR_BITS(AXI_ADDR_BITS), .AXI_ID_BITS(AXI_ID_BITS)\n"
      "    ) u_dispatch (\n"+",\n".join(dispatch)+"\n    );\n\n"
      "    "+P94+" #(\n"
      "        .AXI_ADDR_BITS(AXI_ADDR_BITS), .AXI_ID_BITS(AXI_ID_BITS), .GUARD_DEPTH(GUARD_DEPTH)\n"
      "    ) u_split (\n"+",\n".join(connects)+"\n    );\nendmodule\n"
    ).encode(),len(connects)
def main():
    ap=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    ap.add_argument("--source",type=Path,required=True)
    ap.add_argument("--dispatcher",type=Path,required=True)
    ap.add_argument("--emit",choices=("top","manifest"),required=True)
    arg=ap.parse_args()
    p,q=arg.source.read_bytes(),arg.dispatcher.read_bytes()
    if sha256(p).hexdigest()!=SOURCE or sha256(q).hexdigest()!=OWNER:
        raise ValueError("exact old or dispatcher pin changed")
    data,n=wrapper(p.decode(),q.decode())
    if arg.emit=="manifest":
        data=(json.dumps({"unchanged_p94_sha256":SOURCE,"dispatcher_sha256":OWNER,
            "header_inverse_verified":True,"connected_p94_pins":n,
            "output_sha256":sha256(data).hexdigest()},sort_keys=True)+"\n").encode()
    sys.stdout.buffer.write(data)
    return 0

if __name__=="__main__":
    raise SystemExit(main())

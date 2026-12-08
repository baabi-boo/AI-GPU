#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Place the exact mixed host ahead of the original protected stock system."""
from hashlib import sha256
from pathlib import Path
import argparse,json,re,sys
if not __debug__:
    raise RuntimeError("exact previous interfaces require assertions")
STOCK="VX_dxa_v2_rv64_guarded_role_pair_rs_resident_buffered_snappy_tile"
MIXED="VX_dxa_v2_rv64_guarded_role_pair_rs_resident_mixed_buffered_snappy_tile"
DISPATCH="VX_hbm3e_axi_mixed_profile_dispatch"
S_SHA="feae90fd449093226375d5e52d947d63f550313fa54f8a95c00174eb1fd5246d"
D_SHA="f8c941580c778e384f5d10c88b11622275be0eeac2de2c672da2dc7a1c903ca9"
FIELDS=set("""awvalid awready awaddr awid awlen awsize awburst awlock wvalid wready wdata
    wstrb wlast bvalid bready bid bresp arvalid arready araddr arid arlen arsize
    arburst arlock rvalid rready rid rdata rlast rresp""".split())
BROADCAST=set("""awaddr awid awlen awsize awburst awlock wdata wstrb wlast araddr arid arlen
    arsize arburst arlock""".split())
PACK=r"(?:\[[^\]\n]+\]\s*)*"
ID=r"[A-Za-z_]\w*"
NAME=re.compile(rf"({ID})\s*({PACK})\Z")
WIRE=re.compile(rf"\s*(input|output)\s+(?:wire|logic)\s+({PACK})([^\n]+)\Z")
PARAM=re.compile(rf"\s*(parameter|localparam)\s+[^=\n]+?({ID})\s*=\s*.+\Z")
IFACES={
"VX_mem_bus_if.master icache_bus_if [2*ICACHE_NUM_REQS],":"icache_bus_if",
"VX_mem_bus_if.master ordinary_bus_if [2*DCACHE_NUM_REQS],":"ordinary_bus_if",
"VX_dcr_bus_if.slave dcr_bus_if [2],":"dcr_bus_if",
}
CONDITIONAL="input sysmem_perf_t sysmem_perf [2],"
STATUS=("write_owned","write_profile","read_owned","dispatch_protocol_fault")
HOST_STATUS={n:("host_dispatch_protocol_fault" if n=="dispatch_protocol_fault" else n) for n in STATUS}
def only(s,a,b):
    if s.count(a)!=1:
        raise ValueError("exact header anchor changed: "+a[:100])
    return s.replace(a,b,1)
def boundary(t):
    x=t.index(") (\n");y=t.index("\n);",x)
    return x+4,y
def parse(text,stock=False):
    a,b=boundary(text)
    result={}; ifaces=set(); mode=None
    for source in text[a:b].splitlines():
        line=source.strip()
        if not line or line.startswith("//"):continue
        if stock and line=="`SCOPE_IO_DECL" and mode is None:continue
        if stock and line=="`ifdef PERF_ENABLE" and mode is None:
            mode="PERF";continue
        if stock and line=="`endif" and mode=="PERF":
            mode=None;continue
        if stock and line==CONDITIONAL and mode=="PERF":
            result["sysmem_perf"]=("perf","sysmem_perf_t","[2]");continue
        if stock and line in IFACES and mode is None:
            name=IFACES[line]
            assert name not in result
            result[name]=("interface",line.split()[0],"")
            ifaces.add(name);continue
        parsed=WIRE.fullmatch(line)
        if parsed is None or mode is not None:
            raise ValueError("unrecognized exact declaration: "+line)
        direction,packed,names=parsed.groups()
        for token in names.rstrip(",").split(","):
            match=NAME.fullmatch(token.strip())
            if match is None:raise ValueError("unrecognized declaration name: "+token)
            name,unpacked=match.groups()
            assert name not in result
            result[name]=(direction,"".join(packed.split()),"".join(unpacked.split()))
    assert mode is None
    if stock:assert ifaces==set(IFACES.values()) and "sysmem_perf" in result
    return result

def generate(old,leaf):
    a,b=boundary(old);before=old[:b];ports=parse(old,True); d=parse(leaf)
    for prefix in ("s_","s64_"):
        assert {k.removeprefix(prefix) for k in ports if k.startswith(prefix)}==FIELDS
    assert {k.removeprefix("m_") for k in d if k.startswith("m_")}==FIELDS
    assert set(d)=={"clk","reset","media_open",*STATUS}|{p+x for p in ("s_","m_") for x in FIELDS}
    assert len(FIELDS)==31
    prefix=before[:before.index("module ")]
    pbase=before.index(" #(")+4
    parameters=[PARAM.fullmatch(line) for line in before[pbase:a-4].splitlines() if line.strip()]
    assert all(parameters)
    forwarded=[m[2] for m in parameters if m[1]=="parameter"]
    assert len(forwarded)==18 and len(set(forwarded))==18
    start=before.index("    // Independent, naturally aligned 64-bit host port.")
    stop=before.index("    output wire scalar_protocol_fault,",start)
    scalar=before[start:stop]
    status=("    output wire write_owned, write_profile, host_dispatch_protocol_fault,\n"
            "    output wire [2:0] read_owned,\n\n")
    rem=("    localparam integer ADDR_BITS = 26,\n"
         "    localparam integer GUARD_TAG_BITS = 8,\n")
    comment=("// SPDX-License-Identifier: Apache-2.0\n\n`include \"VX_define.vh\"\n\n"
             "// Optional original mixed host ahead of the unchanged protected stock pair.\n"
             "// The stock fill observer still sees only its original private bulk edges.\n")
    header=only(before,scalar,status)
    header=only(header,prefix,comment)
    header=only(header,"module "+STOCK,"module "+MIXED)
    header=only(header,rem,"")
    reverse=only(header,status,scalar)
    reverse=only(reverse,comment,prefix)
    reverse=only(reverse,"module "+MIXED,"module "+STOCK)
    reverse=only(reverse,"    localparam integer DATA_BITS = 512,\n",rem+"    localparam integer DATA_BITS = 512,\n")
    assert reverse==before
    visible=parse(header+"\n);",True)
    assert set(visible)=={x for x in ports if not x.startswith("s64_")}|set(HOST_STATUS.values())
    assert all(ports[k]==visible[k] for k in ports if k in visible)
    wires=[];dmap=[]
    for name,(_,width,arr) in d.items():
        if name.startswith("m_"):
            assert not arr
            wires.append("    wire "+(width+" " if width else "")+name+";\n")
        else:
            assert HOST_STATUS.get(name,name) in visible
        mapped=HOST_STATUS.get(name,name)
        dmap.append("        ."+name+(f"({mapped})" if name!=mapped else ""))
    original=[]
    for name in ports:
        if name=="sysmem_perf":continue
        if name.startswith(("s_","s64_")):
            field=name.split("_",1)[1]
            profile=int(name.startswith("s64_"))
            signal="m_"+field+(f"[{profile}]" if field not in BROADCAST else "")
            original.append(f"        .{name}({signal})")
        else:
            assert name in visible
            original.append("        ."+name)
    param_map=",\n".join(f"        .{n}({n})" for n in forwarded)
    stock_options=("`ifdef SCOPE\n        .scope_reset, .scope_bus_in, .scope_bus_out,\n`endif\n"
                   "`ifdef PERF_ENABLE\n        .sysmem_perf,\n`endif\n")
    out=(header+"\n);\n"+"".join(wires)+"\n"
        "    "+DISPATCH+" #(\n        .AXI_ADDR_BITS(AXI_ADDR_BITS), .AXI_ID_BITS(AXI_ID_BITS)\n"
        "    ) u_dispatch (\n"+",\n".join(dmap)+"\n    );\n\n"
        "    "+STOCK+" #(\n"+param_map+"\n    ) u_split (\n"
        +stock_options+",\n".join(original)+"\n    );\nendmodule\n")
    assert "u_fill_pair" not in out and "u_split" in out
    return out,{"stock_sha256":S_SHA,"dispatcher_sha256":D_SHA,"output_sha256":sha256(out.encode()).hexdigest(),
                "header_inverse":True,"explicit_original_named_pins":len(original),
                "checked_ports_including_perf":len(ports),"original_parameters":len(forwarded),"port_fields_per_profile":len(FIELDS)}
if __name__=="__main__":
    ap=argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument("--stock",type=Path,required=True);ap.add_argument("--dispatcher",type=Path,required=True)
    ap.add_argument("--emit",choices=("top","manifest"),required=True)
    a=ap.parse_args();basis=a.stock.read_bytes();view=a.dispatcher.read_bytes()
    if sha256(basis).hexdigest()!=S_SHA or sha256(view).hexdigest()!=D_SHA:
        raise ValueError("exact resident stock or exact single-owner dispatcher changed")
    top,info=generate(basis.decode(),view.decode())
    if a.emit=="manifest":print(json.dumps(info,sort_keys=True))
    else:sys.stdout.write(top)

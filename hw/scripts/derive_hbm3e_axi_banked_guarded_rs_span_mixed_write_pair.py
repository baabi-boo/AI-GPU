#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the exact prior read/mount contract next to one new writer leaf."""
from hashlib import sha256
from pathlib import Path
import argparse,json,re,sys
if not __debug__:
    raise RuntimeError("exact P108 port projection requires assertions")

OLD_TOP_SOURCE="6c26f5f1548a31d9da3c4a13b3be9129b11bc146651af783025115ad599954b6"
W_SOURCE="2352dc75ef839a4e12fecbecc54976223d8792ea0c6d7ae955f2fac75e645ad9"
R_SOURCE="f8c941580c778e384f5d10c88b11622275be0eeac2de2c672da2dc7a1c903ca9"
OLD="VX_hbm3e_axi_mixed_profile_dispatch"
NEW="VX_hbm3e_axi_mixed_profile_read_mount"
W="VX_hbm3e_axi_mixed_profile_write_pair"
OLD_MOUNT="VX_hbm3e_axi_banked_guarded_rs_span_mixed_top"
NEW_MOUNT="VX_hbm3e_axi_banked_guarded_rs_span_mixed_write_pair_top"
P94="VX_hbm3e_axi_banked_guarded_rs_span_u64_top"
PORT=re.compile(r"\s*(input|output)\s+(?:wire|logic)\s*((?:\[[^\]\n]+\]\s*)*)\s+(\w+)\s*((?:\[[^\]\n]+\]\s*)*),?")
W_PORT=re.compile(r"[sm]_(?:aw|w|b)\w+\Z")
R_PORT=re.compile(r"[sm]_(?:ar|r)\w+\Z")

def exact(s,a,b):
    if s.count(a)!=1:raise ValueError("old source changed: "+a)
    return s.replace(a,b,1)

def port_block(s):
    a=s.index(") (\n")+4;b=s.index("\n);",a)
    return a,b

def ports(header):
    a,b=port_block(header);result={}
    for line in header[a:b].splitlines():
        if not line.strip() or line.lstrip().startswith("//"):continue
        m=PORT.fullmatch(line)
        if m is None:raise ValueError("unknown port: "+line)
        direction,packed,name,unpacked=m.groups()
        if name in result:raise ValueError("repeated port: "+name)
        result[name]=(direction,"".join(packed.split()),"".join(unpacked.split()))
    return result

def slice_read(old):
    a,b=port_block(old);head=old[:b];after=old[b:];p=ports(old)
    assert sum(bool(W_PORT.fullmatch(n)) for n in p)==34
    assert sum(bool(R_PORT.fullmatch(n)) for n in p)==28
    old_port_lines=head[a:].splitlines()
    filtered=[]
    for line in old_port_lines:
        m=PORT.fullmatch(line)
        if m and (W_PORT.fullmatch(m[3]) or m[3] in {"write_owned","write_profile"}):continue
        if line.lstrip().startswith("//") and any(x in line.lower() for x in ("axi w","write","b ports")):continue
        filtered.append(line)
    read=head[:a]+re.sub(r"\n{3,}", "\n\n", "\n".join(filtered))
    read=exact(read,"module "+OLD,"module "+NEW)
    read=exact(read,"    input wire media_open,",
               "    input wire media_open,\n"
               "    input  wire                    write_fault_now,\n"
               "    input  wire                    write_protocol_fault,\n"
               "    output wire                    fresh_aw_allow,")
    o=after.index("    assign {m_awaddr")
    e=after.index("    assign {m_araddr",o)
    after=after[:o]+after[e:]
    o=after.index("    // Hold the routing grant")
    e=after.index("    // Fixed reservations",o)
    after=after[:o]+after[e:]
    after=exact(after,"logic [1:0] bad_b_head_q, bad_r_head_q;","logic [1:0] bad_r_head_q;")
    after=exact(after,"    wire fresh_allow = media_open && !dispatch_protocol_fault && !fault_now;",
            "    wire fresh_allow = media_open && !dispatch_protocol_fault && !fault_now;\n"
            "    assign fresh_aw_allow = fresh_allow;")
    after=exact(after,"    wire [1:0] bad_b_now = m_bvalid & ~b_match;\n","")
    after=exact(after,"(|bad_b_now)","write_fault_now || write_protocol_fault")
    after=exact(after,"            bad_b_head_q <= '0;\n","")
    after=exact(after,"            bad_b_head_q <= bad_b_head_q | bad_b_now;\n","")
    begin=after.index("`ifndef SYNTHESIS")
    # Keep all original AR/R safety assertions; project only shared/write clauses.
    assertions=after[begin:]
    # Derive old per-edge equivalence and cold guard on the read interface.
    o=assertions.index("        $onehot0")
    e=assertions.index("    assert property", assertions.index("&& m_awvalid",o))
    assertions=assertions[:o]+"""        $onehot0(m_arvalid) && $onehot0(m_rready));
    assert property (@(posedge clk) disable iff (reset)
        (ar_fire == (|(m_arvalid & m_arready))) && (r_fire == (|(m_rvalid & m_rready))));
    assert property (@(posedge clk) disable iff (reset)
        !media_open && !mount_seen_q |-> !s_arready && m_arvalid == 0 && !fresh_aw_allow);
"""+assertions[e:]
    for marker,endmarker in (
        ("        (|(m_awvalid & ~m_awready))", "        (|(m_arvalid & ~m_arready))"),
        ("        (|(m_wvalid & ~m_wready))", "        s_rvalid && !s_rready"),
    ):
        o=assertions.rindex("    assert property",0,assertions.index(marker))
        e=assertions.rindex("    assert property",0,assertions.index(endmarker))
        assertions=assertions[:o]+assertions[e:]
    for suffix in ("q","now"):
        assertions=exact(assertions,f"(m_bready & bad_b_head_{suffix}) == 0 && " if suffix=="q"
                                  else "(m_bready & bad_b_now) == 0 && ","")
    after=after[:begin]+assertions
    out=read+after
    q=ports(out)
    removed={n for n in p if W_PORT.fullmatch(n)}|{"write_owned","write_profile"}
    introduced={"write_fault_now","write_protocol_fault","fresh_aw_allow"}
    assert set(p)-set(q)==removed and set(q)-set(p)==introduced
    assert {n:p[n] for n in p if n not in removed}=={n:q[n] for n in q if n not in introduced}
    # Prove arithmetic, selection and retirement text for the read slots is untouched.
    lo="    // Fixed reservations"
    hi="    // A head refused"
    assert old[old.index(lo):old.index(hi)]==out[out.index(lo):out.index(hi)]
    if re.search(r"\b(?:m_(?:aw|w|b)\w+|s_(?:aw|w|b)\w+|bad_b\w+|aw_fire|b_fire|w_fire|write_owned|write_profile)\b",out):
        raise ValueError("old writer state stayed in the read projection")
    return out

def wrapper(old_top,read,writer,old_leaf):
    q=ports(read);r=ports(writer);orig=ports(old_top)
    assert set(r)=={"clk","reset","fresh_allow","write_owned","w_head_valid","w_head_profile","write_fault_now","write_protocol_fault"}|{n for n in ports(old_leaf) if W_PORT.fullmatch(n)}
    oldports=ports(old_leaf)
    assert all(r[n]==oldports[n] for n in r if W_PORT.fullmatch(n))
    layout=exact(old_top,"module "+OLD_MOUNT,"module "+NEW_MOUNT)
    layout=exact(layout,"    output wire write_owned,\n    output wire write_profile,",
                        "    output wire [1:0] write_owned,\n    output wire w_head_valid,\n    output wire w_head_profile,")
    layout=exact(layout,"// One serialized write ownership and full cross-profile read reservation.",
        "// Bounded one original write context per profile, one ordered W stream.\n"
        "// The existing full cross-profile read reservation is unchanged.")
    a=layout.index("    "+OLD+" #(\n");b=layout.index("    "+P94+" #(\n",a)
    before=layout[:a];after=layout[b:]
    def inst(module,instance,portmap,names):
        sigs=[f"        .{n}" if n not in portmap else f"        .{n}({portmap[n]})" for n in names]
        return ("    "+module+" #(\n        .AXI_ADDR_BITS(AXI_ADDR_BITS), .AXI_ID_BITS(AXI_ID_BITS)\n"
              f"    ) {instance} (\n"+",\n".join(sigs)+"\n    );\n\n")
    extras="    wire fresh_aw_allow, write_fault_now, write_protocol_fault;\n\n"
    new=before+extras+inst(NEW,"u_read_mount",{},q)+inst(W,"u_write_pair",{"fresh_allow":"fresh_aw_allow"},r)+after
    assert new[new.index("    "+P94+" #(\n"):]==old_top[old_top.index("    "+P94+" #(\n"):]
    p=ports(new)
    assert set(p)-set(orig)=={"w_head_valid","w_head_profile"} and set(orig)-set(p)=={"write_profile"}
    assert all(p[k]==orig[k] for k in set(p)&set(orig) if k!="write_owned")
    return new

if __name__=="__main__":
    cli=argparse.ArgumentParser(allow_abbrev=False)
    cli.add_argument("--old-read",type=Path,required=True)
    cli.add_argument("--old-top",type=Path)
    cli.add_argument("--writer",type=Path)
    cli.add_argument("--emit",choices=("read","top","manifest"),required=True)
    o=cli.parse_args()
    raw=o.old_read.read_bytes()
    if sha256(raw).hexdigest()!=R_SOURCE:raise ValueError("P107 owner changed")
    OLD_READ=raw.decode()
    read=slice_read(OLD_READ)
    if o.emit=="read":sys.stdout.write(read);raise SystemExit
    t=o.old_top.read_bytes();w=o.writer.read_bytes()
    if sha256(t).hexdigest()!=OLD_TOP_SOURCE or sha256(w).hexdigest()!=W_SOURCE:
        raise ValueError("exact P107 wrapper or P108 writer pin changed")
    top=wrapper(t.decode(),read,w.decode(),OLD_READ)
    if o.emit=="top":sys.stdout.write(top)
    else:print(json.dumps({"p107_owner":R_SOURCE,"p107_wrapper":sha256(t).hexdigest(),
        "writer":sha256(w).hexdigest(),"projected_read":sha256(read.encode()).hexdigest(),
        "projected_top":sha256(top.encode()).hexdigest(),"old_read_reservation_unchanged":True,
        "entire_old_p94_port_map_unchanged":True},sort_keys=True))

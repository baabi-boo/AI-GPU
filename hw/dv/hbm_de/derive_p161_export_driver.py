#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Extend the P160 stock scorer without replacing its independent I32 oracle."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN = "c804574edd72ea1c4004307aae434e99b06a9013d51050696ad665af921687d5"
TOP = "tb_p161_guarded_gzip128_tmem_export"

def project(raw):
    if sha256(raw).hexdigest() != PIN:
        raise ValueError("not the exact P160 configured driver")
    text = raw.decode("ascii")
    edits = []

    def replace(old, new, count=1):
        nonlocal text
        if old == new or text.count(old) != count:
            raise ValueError(f"invalid P161 driver anchor {old[:65]!r}")
        text = text.replace(old, new)
        edits.append((new, old, count))

    replace("tb_p160_guarded_gzip128_tmem_retired", TOP, 2)
    replace("constexpr unsigned epoch=", """constexpr unsigned dst=(first+owned)*64, dstbeat=dst/64, export_tag=0x9b;
static_assert(dst==0x300 && dstbeat==12);
constexpr unsigned epoch=""")
    replace("    bool bad_crc, bad_read;", """    bool bad_crc, bad_read, media_error;
    unsigned auth_take=0, cfg_take=0, cfg_paid=0, cfg_hold=0, auth_paid=0, auth_hold=0;
    unsigned export_take=0, export_paid=0, export_hold=0;
    unsigned client_take=0, client_paid=0, client_hold=0;
    unsigned native_write=0, native_write_paid=0, phy_write=0, phy_write_paid=0;
    unsigned phy_write_cycle=0;
    Code expected_write_code() const {
        Beat data{};
        for(unsigned i=0;i<8;++i)
            for(unsigned b=0;b<8;++b)
                data[8*i+b]=Byte(expected_transfer(2,i)>>(8*b));
        return secded(data);
    }""")
    replace("                    code=media[f.beat-first];",
"""                    if(f.beat==dstbeat) {
                        if(media_error) d.phy_cpl_error|=1u<<c;
                    } else code=media[f.beat-first];""")
    start = text.index("    void observe_memory()")
    end = text.index("    void observe_import()", start)
    replace(text[start:end], """    void observe_memory() {
        if(d.native_req_valid) {
            const unsigned beat=d.native_req_beat, id=d.native_req_tag;
            if(d.native_req_write) {
                require(!bad_crc && !bad_read && client_take==1 && beat==dstbeat,
                        "outside or early native output write");
                if(d.native_req_ready) {
                    require(!native_owned[id] && ++native_write==1,"duplicate native output debt");
                    native_owned[id]=beat;
                }
            } else {
                require(beat>=first && beat<first+owned,"native read span/direction");
                if(d.native_req_ready) {
                    require(!native_owned[id],"native source tag was already owed");
                    native_owned[id]=beat;
                    ++native_takes[beat-first];
                }
            }
        }
        for(unsigned c=0;c<2;++c) {
            if(bit(d.phy_cpl_valid&d.phy_cpl_ready,c)) {
                require(!return_queue[c].empty(),"completion with no actual PHY debt");
                const auto f=return_queue[c].front();
                require(f.token==d.phy_cpl_token[c] && t>=f.due,"incorrect PHY completion token/time");
                if(f.beat==dstbeat)
                    require(bit(d.phy_cpl_error,c)==media_error && t-phy_write_cycle>=hold &&
                            ++phy_write_paid==1,"wrong original held PHY WRITE return");
                else ++phy_pays[f.beat-first];
                return_queue[c].pop_front();
            }
            if(bit(d.phy_cmd_valid,c)) {
                const unsigned op=d.phy_cmd_op[c];
                if(op==read_op || op==write_op) {
                    const unsigned beat=(((d.phy_cmd_row[c]*8u+d.phy_cmd_bank[c])*64u
                                           +d.phy_cmd_col[c])*2u)+c;
                    if(op==write_op)
                        require(!bad_crc && !bad_read && native_write==1 && beat==dstbeat,
                                "write before original exact native debt");
                    else require(beat>=first && beat<first+owned,"PHY read outside exact source");
                    if(bit(d.phy_cmd_ready,c)) {
                        for(const auto& old:return_queue[c])
                            require(old.token!=d.phy_cmd_token[c],"PHY token reused before pay");
                        if(op==write_op) {
                            require(++phy_write==1,"duplicate physical WRITE");
                            const Code code=expected_write_code();
                            for(unsigned b=0;b<72;++b)
                                require(Byte(d.phy_cmd_wcode[c][b/4]>>(8*(b%4)))==code[b],
                                        "exact signed tile SECDED physical WRITE payload");
                            phy_write_cycle=t;
                            return_queue[c].push_back({d.phy_cmd_token[c],beat,t+hold+3});
                        } else {
                            require(++phy_takes[beat-first]<=native_takes[beat-first],
                                    "PHY source read before native debt");
                            return_queue[c].push_back({d.phy_cmd_token[c],beat,t+7+c});
                        }
                    }
                }
            }
        }
        if(d.native_rsp_valid && d.native_rsp_ready) {
            const unsigned id=d.native_rsp_tag, beat=native_owned[id];
            if(d.native_rsp_write)
                require(beat==dstbeat && phy_write_paid==1 &&
                        d.native_rsp_error==media_error && ++native_write_paid==1,
                        "wrong original native output terminal");
            else {
                require(!d.native_rsp_error && beat>=first && beat<first+owned,"unexpected native source terminal");
                require(++native_pays[beat-first]<=phy_pays[beat-first],"native pay before physical return");
            }
            native_owned[id]=0;
        }
    }
""")
    replace("    void tick() {", """    void observe_export() {
        require(!d.grant_protocol_fault && !d.export_protocol_fault,"unexpected scoped export fault");
        if(!write_result)
            require(!d.auth_ready && !d.watch_cfg_valid && !d.dest_grant_live &&
                    !d.export_cmd_ready && !d.watch_client_valid,"output authorized before original write pay");
        if(d.auth_valid && d.auth_ready)
            require(!bad_crc && d.write_retired && write_result==1 && ++auth_take==1,"auth before original paid retirement");
        if(d.watch_cfg_valid && d.watch_cfg_ready)
            require(auth_take==1 && ++cfg_take==1,"unexpected actual window config request");
        if(d.watch_cfg_rsp_valid) {
            require(cfg_take==1 && !d.dest_grant_live && !d.export_cmd_ready,"held stock cfg authorized output");
            if(d.watch_cfg_rsp_ready) require(++cfg_paid==1,"duplicate cfg payment");
            else ++cfg_hold;
        }
        if(d.auth_rsp_valid) {
            require(cfg_paid==1 && d.auth_rsp_epoch==epoch && d.auth_rsp_tag==0x9d &&
                    !d.auth_rsp_status && d.auth_rsp_cfg_paid && !d.auth_rsp_cfg_status &&
                    !d.dest_grant_live && !d.export_cmd_ready,"held auth promoted grant");
            if(d.auth_rsp_ready) require(++auth_paid==1,"duplicate public auth");
            else ++auth_hold;
        }
        if(d.export_cmd_valid && d.export_cmd_ready)
            require(auth_paid==1 && d.dest_grant_live && read_command==1 && ++export_take==1,
                    "public export was not jointly accepted with actual P160 row command");
        if(d.watch_client_valid) {
            require(!bad_crc && !bad_read && export_take==1 && read_result==1 &&
                    d.watch_client_beat==dstbeat && d.watch_client_strobe==UINT64_MAX,
                    "guard WRITE before exact read or wrong outbound geometry");
            for(unsigned i=0;i<8;++i)
                require(d.watch_client_data[i]==expected_transfer(2,i),"stock client independent signed I32 data mismatch");
            if(d.watch_client_ready) require(++client_take==1,"duplicate actual window client request");
        }
        if(d.watch_client_rsp_valid) {
            require(client_take==1 && native_write_paid==1 && !d.export_rsp_valid &&
                    d.watch_client_rsp_status==(media_error?5:0),"wrong or premature stock client receipt");
            if(d.watch_client_rsp_ready) require(++client_paid==1,"duplicate window client payment");
            else ++client_hold;
        }
        if(d.export_rsp_valid) {
            require(export_take==1 && read_result==1 && !bad_crc &&
                    d.export_rsp_epoch==epoch && d.export_rsp_desc_id==desc &&
                    d.export_rsp_tag==export_tag && d.export_rsp_dst==dst &&
                    d.export_rsp_status==(bad_read?3:(media_error?4:0)) &&
                    d.export_rsp_verified_bytes==((bad_read||media_error)?0:64) &&
                    d.export_rsp_read_paid && d.export_rsp_read_status==(bad_read?2:0) &&
                    d.export_rsp_ld_paid && !d.export_rsp_ld_status && d.export_rsp_ld_lane_mask==0xff &&
                    !d.export_rsp_ld_ecc_ce && !d.export_rsp_ld_ecc_ue &&
                    d.export_rsp_write_paid==!bad_read &&
                    d.export_rsp_write_status==(media_error?5:0) &&
                    d.export_rsp_write_error==media_error && !d.export_rsp_write_corrected &&
                    client_paid==unsigned(!bad_read),"final scoped typed receipt does not match real paid work");
            if(d.export_rsp_ready) require(++export_paid==1,"duplicate public export receipt");
            else ++export_hold;
        }
    }
    void tick() {""")
    replace("            observe_retirement();", """            observe_retirement();
            observe_export();""")
    replace("    explicit Trial(bool corrupt,bool altered):bad_crc(corrupt),bad_read(altered) {",
            "    explicit Trial(bool corrupt,bool altered,bool failed):bad_crc(corrupt),bad_read(altered),media_error(failed) {")
    replace("        d.read_cmd_epoch=epoch; d.read_cmd_desc_id=desc; d.read_cmd_valid=0;",
"""        d.auth_valid=0; d.auth_rsp_ready=0; d.cfg_terminal_allow=0;
        d.auth_epoch=epoch; d.auth_base=dst; d.auth_end=dst+64;
        d.export_cmd_epoch=epoch; d.export_cmd_desc_id=desc; d.export_cmd_tag=export_tag; d.export_cmd_dst=dst;
        d.export_cmd_valid=0; d.export_rsp_ready=0; d.write_terminal_allow=0;""")
    replace("d.write_rsp_ready=0; d.read_rsp_ready=0;", "d.write_rsp_ready=0; d.read_terminal_allow=0;")
    replace("while(bad_crc ? result==0 : read_result==0)", "while(bad_crc ? result==0 : export_paid==0)")
    replace("            d.read_cmd_valid=read_command==0; // Pending throughout the write sequence.",
"""            d.auth_valid=auth_take==0; // Pending until genuine original retirement.
            d.cfg_terminal_allow=cfg_hold>=hold;
            d.auth_rsp_ready=auth_hold>=hold;
            d.export_cmd_valid=export_take==0;
            d.write_terminal_allow=client_hold>=hold;
            d.export_rsp_ready=export_hold>=hold;""")
    replace("d.read_rsp_ready=read_hold>=hold;", "d.read_terminal_allow=read_hold>=hold;")
    replace('        std::printf("PASS p160_tmem_retired_%s' + text.split('        std::printf("PASS p160_tmem_retired_%s',1)[1].split("        d.final();",1)[0],
"""        if(bad_crc) {
            require(!auth_take && !cfg_take && !auth_paid && !export_take && !export_paid,
                    "CRC corruption leaked destination authorization");
        } else {
            require(auth_take==1 && cfg_take==1 && cfg_paid==1 && auth_paid==1 &&
                    cfg_hold>=hold && auth_hold>=hold && export_take==1 &&
                    export_paid==1 && export_hold>=hold,"missing scoped original auth/export hold");
        }
        const unsigned writes_expected=unsigned(!bad_read && !bad_crc);
        require(client_take==writes_expected && native_write==writes_expected &&
                phy_write==writes_expected && phy_write_paid==writes_expected &&
                native_write_paid==writes_expected && client_paid==writes_expected &&
                (!writes_expected || client_hold>=hold),"actual one-write versus no-write obligation");
        std::printf("PASS p161_tmem_export_%s checks=%u cycles=%u source_native=%u source_phy=%u writes=%u phy_writes=%u paid=%u\\n",
                    bad_crc?"bad_crc":(bad_read?"clean_mismatch":(media_error?"write_media":"guarded_export")),
                    checks,t,sum(native_pays),sum(phy_pays),native_write_paid,phy_write_paid,export_paid);
""")
    replace('    if(argc>1&&!bad&&!altered) return 2;\n    try { Trial(bad,altered).run();',
"""    const bool media=argc==2 && std::string(argv[1])=="write-media";
    if(argc>1&&!bad&&!altered&&!media) return 2;
    try { Trial(bad,altered,media).run();""")
    replace("FAIL p160 %s", "FAIL p161 %s")
    inverse = text
    for new, old, count in reversed(edits):
        if inverse.count(new) != count:
            raise ValueError(f"cannot reverse {new[:55]!r}")
        inverse = inverse.replace(new, old)
    if inverse.encode("ascii") != raw:
        raise ValueError("lost exact P160 driver identity")
    return text.encode("ascii")

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    code = project(args.source.read_bytes())
    with args.out.open("xb") as out:
        out.write(code)
    print(sha256(code).hexdigest())

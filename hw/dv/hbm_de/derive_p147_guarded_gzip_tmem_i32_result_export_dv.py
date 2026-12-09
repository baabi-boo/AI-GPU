#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Source-pin and invert the mounted P147 board and C++ transformations."""
import hashlib
from pathlib import Path

TARGET = "tb_guarded_gzip_tmem_i32_result_export_top"
BOARD_SHA = "eeee060ed0f64b148d306229d6f70a5acfb07967d0cce108b3a8081a8978f824"
BOARD_GIT = "babd085860c11af522f03309e652a09767348c3d"

PUBLIC = {
    "export_cmd_valid": ("i", 1), "export_cmd_ready": ("o", 1),
    "export_cmd_result_tag": ("i", 8), "export_cmd_tag": ("i", 8),
    "export_ld_terminal_allow": ("i", 1), "export_b_terminal_allow": ("i", 1),
    "export_result_valid": ("o", 1), "export_result_ready": ("i", 1),
    "export_result_tag": ("o", 8), "export_result_source_tag": ("o", 8),
    "export_result_status": ("o", 3), "export_result_ld_paid": ("o", 1),
    "export_result_ld_status": ("o", 3), "export_result_ld_ecc_ce": ("o", 1),
    "export_result_ld_ecc_ue": ("o", 1), "export_result_window_paid": ("o", 1),
    "export_result_window_status": ("o", 3), "export_result_axi_b_paid": ("o", 1),
    "export_result_axi_bresp": ("o", 2), "export_published": ("o", 1),
    "host_read_access": ("o", 1), "window_installed": ("o", 1),
    "host_arvalid": ("i", 1), "host_arready": ("o", 1), "host_araddr": ("i", 48),
    "host_arid": ("i", 8), "host_arlen": ("i", 8), "host_arsize": ("i", 3),
    "host_arburst": ("i", 2), "host_arlock": ("i", 1),
    "host_rvalid": ("o", 1), "host_rready": ("i", 1), "host_rid": ("o", 8),
    "host_rdata": ("o", 512), "host_rlast": ("o", 1), "host_rresp": ("o", 2),
}
OBSERVER = {}
for name, width in {"valid":1,"ready":1,"enable":1,"allow_read":1,"allow_write":1,"window_base":32,
                    "window_end":32,"tag":8,"rsp_valid":1,"rsp_ready":1,"rsp_tag":8,"rsp_status":2}.items():
    OBSERVER["cfg_"+name] = (width, "u_axi_window.cfg_"+name)
for name, width in {"awvalid":1,"awready":1,"awaddr":48,"awid":8,"awlen":8,"awsize":3,
                    "awburst":2,"awlock":1,"wvalid":1,"wready":1,"wdata":512,"wstrb":64,
                    "wlast":1,"bvalid":1,"bready":1,"bid":8,"bresp":2,"arvalid":1,"arready":1,
                    "window_open":1,"axi_write_pending":1,"axi_read_pending":1}.items():
    label = name if name.startswith("axi_") else "axi_"+name
    OBSERVER[label] = (width, "u_axi_window."+(name if name.startswith(("window_", "axi_")) else "s_"+name))
for name, width in {"valid":1,"op":2,"tag":8,"status":3,"corrected":1}.items():
    OBSERVER["window_result_"+name] = (width, "u_axi_window.window_result_"+name)
for direction, record in (
    ("req", {"valid":1,"ready":1,"op":2,"beat":25,"tag":8,"data":512,"strobe":64}),
    ("rsp", {"valid":1,"ready":1,"op":2,"tag":8,"data":512,"error":1,"corrected":1}),
):
    for name, width in record.items():
        OBSERVER["eg_guard_"+direction+"_"+name] = (width, f"u_guarded.{direction}_{name}[2]")
for name in ("export_take","ld_take","ld_pay","aw_take","w_take","window_take","b_take","rsp_take"):
    OBSERVER["eg_owner_"+name] = (1, "u_egress."+name)


def pins(data):
    return (hashlib.sha256(data).hexdigest(),
            hashlib.sha1(f"blob {len(data)}\0".encode()+data).hexdigest())


class Projection:
    def __init__(self, original, sha, blob):
        if pins(original) != (sha, blob):
            raise ValueError("not the exact frozen ancestor")
        self.original = original.decode("ascii")
        self.text = self.original
        self.edits = []
    def replace(self, before, after, count=1):
        if not before or (count > 1 and not after) or self.text.count(before) != count:
            raise ValueError(f"nonexact anchor ({self.text.count(before)}/{count}): {before[:100]!r}")
        pos = self.text.index(before)
        if count > 1:
            self.edits.append((-1, before, after, count))
            self.text = self.text.replace(before, after)
        else:
            self.edits.append((pos, before, after, 1))
            self.text = self.text[:pos]+after+self.text[pos+len(before):]
    def section(self, start, stop, after):
        if self.text.count(start) != 1 or self.text.count(stop) != 1:
            raise ValueError(f"nonunique section anchors: {start!r} through {stop!r}")
        i, j = self.text.index(start), self.text.index(stop)
        if i >= j:
            raise ValueError(f"unmatched section: {start!r}")
        self.replace(self.text[i:j], after)
    def finish(self):
        sib = self.text
        for pos, before, after, count in reversed(self.edits):
            if pos < 0:
                if sib.count(after) != count:
                    raise ValueError("ambiguous global inverse")
                sib = sib.replace(after, before)
            else:
                if sib[pos:pos+len(after)] != after:
                    raise ValueError("changed inverse anchor")
                sib = sib[:pos]+before+sib[pos+len(after):]
        if sib != self.original:
            raise ValueError("inverse did not recover the pinned ancestor")
        return self.text.encode("ascii"), len(self.edits)


def io(direction, width, name):
    size = "" if width == 1 else f"[{width-1}:0]"
    return f"    {'input' if direction=='i' else 'output'} wire {size:8s} {name},\n"


def project_board(original):
    p = Projection(original, BOARD_SHA, BOARD_GIT)
    old = "tb_guarded_gzip_tmem_i32_writeback_top"
    p.replace("module "+old+" (", "module "+TARGET+" (")
    p.replace("// Verification-only passive shell for the optional gzip/TMEM/INT8 tile composition.\n",
              "// Verification-only passive shell for the protected TMEM result egress.\n")
    for name, shape in (("cmd_window_base","[31:0]"),("cmd_window_end","[31:0]"),
                        ("result_ld_valid",""),("result_ld_tag","[7:0]"),("result_ld_rsp_ready","")):
        import re
        matches = re.findall(r"(?m)^    input  wire[ \t]+(?:\[[^\]]+\][ \t]+)?"+name+r",$",p.text)
        if len(matches) != 1 or (shape and shape not in matches[0]):
            raise ValueError(f"unknown unchanged passive wire {name}")
        p.replace(matches[0], matches[0].replace("input  wire","output wire",1))
    p.replace("    output wire [1:0]   route_store_phase,\n",
              "".join(io(dr, wi, name) for name,(dr,wi) in PUBLIC.items())
              +"\n"+"".join(io("o",wi,name) for name,(wi,_) in OBSERVER.items())
              +"\n    output wire [1:0]   route_store_phase,\n")
    p.replace("    wire [1:0][1:0] req_ops, rsp_ops;\n    wire [1:0][24:0] req_beats;\n"
              "    wire [1:0][7:0] req_tags, rsp_tags;\n    wire [1:0][511:0] req_data, rsp_data_full;\n"
              "    wire [1:0][63:0] req_strobes;\n    wire [7:0][63:0] ld_data;\n",
              "    wire [7:0][63:0] ld_data;\n")
    p.replace("    wire VX_tmem_pkg::tmem_status_e native_result_tmem_status, native_result_ld_status;\n",
              "    wire VX_tmem_pkg::tmem_status_e native_result_tmem_status, native_export_ld_status;\n")
    p.replace("    assign result_ld_rsp_status = native_result_ld_status;\n",
              "    assign export_result_ld_status = native_export_ld_status;\n")
    # Existing P146 passive observations are otherwise unchanged.
    p.replace("u_dut.", "u_dut.u_pipeline.", original.decode("ascii").count("u_dut."))
    p.replace("u_memory.", "u_dut.u_guarded.", original.decode("ascii").count("u_memory."))
    old_begin = "    VX_dxa_v2_guarded_gzip_tmem_i32_writeback_top u_dut (\n"
    after = "    assign native_req_valid = u_dut.u_guarded.native_req_valid;\n"
    base = ("clk reset cmd_valid cmd_ready cmd_tag cmd_base cmd_bytes source_terminal_allow gzip_terminal_allow "
            "rsp_valid rsp_ready rsp_tag rsp_status allocation_ready allocation_fault published protocol_fault "
            "compute_cmd_valid compute_cmd_ready compute_cmd_tag ld_terminal_allow array_terminal_allow tile_terminal_allow "
            "result_valid result_ready result_tag result_status result_tile_paid result_tile_status result_tile_flags "
            "result_tmem_paid result_tmem_status result_write_mask guard_protocol_fault source_protocol_fault "
            "phy_cmd_valid phy_cmd_ready phy_cmd_op phy_cmd_bank phy_cmd_row phy_cmd_col phy_cmd_token "
            "phy_cmd_wcode phy_cpl_valid phy_cpl_ready phy_cpl_token phy_cpl_rcode phy_cpl_error "
            "refresh_overdue phy_protocol_fault shared_guard_fault").split()
    aliases = {"result_tile_flags":"native_result_tile_flags", "result_tmem_status":"native_result_tmem_status",
               "export_result_ld_status":"native_export_ld_status","shared_guard_fault":"backend_guard_protocol_fault"}
    connections = ",\n".join(f"        .{x}({aliases[x]})" if x in aliases else f"        .{x}"
                            for x in base+list(PUBLIC))
    extra = ("cmd_window_base cmd_window_end result_access result_ld_valid result_ld_ready result_ld_tag "
             "result_ld_rsp_valid result_ld_rsp_ready result_ld_rsp_tag result_ld_rsp_status "
             "result_ld_rsp_lane_mask result_ld_rsp_last result_ld_rsp_ecc_ce result_ld_rsp_ecc_ue").split()
    extra_aliases = {"native_result_load_data":"result_ld_rsp_data"}
    map_child = "\n".join(f"    assign {x} = u_dut.u_pipeline.{y};" for x,y in
                          [(x,x) for x in extra]+list(extra_aliases.items()))
    bit_passthrough = "\n".join(f"    assign guard_{d}_{x} = u_dut.u_pipeline.guard_{d}_{x};" for d,x in
                               (("req","valid"),("req","ready"),("rsp","valid"),("rsp","ready"),
                                ("rsp","corrected"),("rsp","error")))
    unpack_passthrough = "\n".join(f"        assign guard_{d}_{x}[p] = u_dut.u_pipeline.guard_{d}_{x}[p];"
        for d,fields in (("req",("op","beat","tag","data","strobe")),("rsp",("op","tag","data"))) for x in fields)
    taps = "\n".join(f"    assign {x} = u_dut.{y};" for x,(_,y) in OBSERVER.items())
    p.section(old_begin,after,"    VX_dxa_v2_guarded_gzip_tmem_i32_result_export_top u_dut (\n"
              +connections+"\n    );\n\n"+map_child+"\n"+bit_passthrough+"\n"
              +"    for (genvar p = 0; p < 2; ++p) begin : g_guard\n"+unpack_passthrough
              +"\n    end\n\n"+taps+"\n\n")
    return p.finish()


EXPORT_MONITOR = r'''    struct ExportFlight {
        unsigned guard_at = never, guard_tag = never, guard_pay = never;
        unsigned native_at = never, native_tag = never, native_pay = never;
        unsigned phy_at = never, phy_token = never, phy_due = never, phy_pay = never;
        HbmCode write_code{};
    };
    ExportFlight hbm_write{}, host_read{};
    std::array<HbmCode, 3> export_media{}, export_initial{};
    std::array<HbmCode, 3> source_initial{};
    Beat captured_ld{};
    unsigned cfg_at = never, cfg_pay_at = never, egress_at = never;
    unsigned aw_at = never, w_at = never, b_offer_at = never, b_at = never, window_wr_at = never, window_rd_at = never;
    unsigned export_offer_at = never, export_pay_at = never, host_ar_at = never, host_r_offer_at = never, host_r_at = never;
    unsigned export_blocked = 0, write_wait = 0, b_held = 0, export_held = 0, host_blocked = 0, host_r_held = 0;
    unsigned backend_stores = 0, host_retry_held = 0, result_status_seen = never, b_seen = never, window_seen = never;
    Word host_sentinel = 0;
    bool prev_b_held = false, prev_export_held = false, prev_host_r_held = false;

    bool failed_write() const { return mode == Mode::WriteMediaError; }

    Beat result_bytes() const {
        Beat bytes{};
        for (unsigned w = 0; w < lane_count; ++w)
            for (unsigned j = 0; j < 8; ++j)
                bytes[w * 8 + j] = Byte(result_words[w] >> (8 * j));
        return bytes;
    }

    void seed_egress_model() {
        source_initial = code;
        std::array<Beat, 3> seed{};
        for (unsigned k = 0; k < seed.size(); ++k) {
            for (unsigned i = 0; i < seed[k].size(); ++i)
                seed[k][i] = Byte(0xf2u ^ (17u * i + 53u * k));
            export_initial[k] = media_secded(seed[k]);
        }
        export_media = export_initial;
        need(export_initial[0] != export_initial[1] && export_initial[0] != export_initial[2]
            && export_initial[1] != export_initial[2] && export_initial[1] != media_secded(result_bytes()),
            "modeled destination and neighboring original codewords must be distinct");
    }

    unsigned phy_beat(unsigned lane) const {
        return (((unsigned(d.phy_cmd_row[lane]) * 8 + d.phy_cmd_bank[lane]) * 64 + d.phy_cmd_col[lane]) * 2) + lane;
    }

    bool is_egress_phy(unsigned lane) const {
        const auto op = d.phy_cmd_op[lane];
        return (op == phy_read || op == phy_write) && phy_beat(lane) == export_beat;
    }

    ExportFlight* egress_phy_debt(unsigned lane) {
        if (lane != export_lane) return nullptr;
        ExportFlight* wr = before(hbm_write.phy_at) && hbm_write.phy_pay == never ? &hbm_write : nullptr;
        ExportFlight* rd = before(host_read.phy_at) && host_read.phy_pay == never ? &host_read : nullptr;
        need(!wr || !rd, "two egress data commands unexpectedly own the same physical lane");
        return wr ? wr : rd;
    }

    ExportFlight* egress_native_return() {
        if (!d.native_rsp_valid) return nullptr;
        ExportFlight* wr = before(hbm_write.native_at) && hbm_write.native_pay == never
                        && hbm_write.native_tag == d.native_rsp_tag ? &hbm_write : nullptr;
        ExportFlight* rd = before(host_read.native_at) && host_read.native_pay == never
                        && host_read.native_tag == d.native_rsp_tag ? &host_read : nullptr;
        need(!wr || !rd, "two egress native owners alias one live tag");
        return wr ? wr : rd;
    }

    void export_transport() {
        if (d.eg_guard_req_valid) {
            const bool write = d.eg_guard_req_op == 1;
            auto& f = write ? hbm_write : host_read;
            need((write || d.eg_guard_req_op == 0) && d.eg_guard_req_beat == export_beat && f.guard_at == never,
                "shared guard offered a duplicate or wrong bounded result op/address");
            if (write) {
                need(before(w_at) && before(result_ld_pay_at) && captured_ld == result_bytes()
                    && unpack<64>(d.eg_guard_req_data) == captured_ld && d.eg_guard_req_strobe == ~Quad{0},
                    "real protected WRITE not fed by paid TMEM and preceding full-strobe W");
            } else {
                need(!failed_write() && before(host_ar_at) && before(export_pay_at) && before(hbm_write.phy_pay)
                    && unpack<64>(d.eg_guard_req_data) == Beat{} && d.eg_guard_req_strobe == 0,
                    "new guarded READ was not independently authorized by the actual host AR");
            }
            if (d.eg_guard_req_ready) {
                f.guard_at = cycles;
                f.guard_tag = d.eg_guard_req_tag;
            }
        }
        if (d.native_req_valid && d.native_req_beat == export_beat) {
            const bool write = d.native_req_write;
            auto& f = write ? hbm_write : host_read;
            need(before(f.guard_at) && f.native_at == never
                && unpack<64>(d.native_req_data) == (write ? captured_ld : Beat{}),
                "shared native result request detached from true guard or changed source payload");
            for (const auto& source : this->f)
                need(source.native_tag == never || source.native_paid || source.native_tag != d.native_req_tag,
                    "new physical egress alias with an outstanding original source tag");
            if (d.native_req_ready) {
                f.native_at = cycles;
                f.native_tag = d.native_req_tag;
            }
        }
        for (unsigned lane = 0; lane < 2; ++lane) {
            if (bit(d.phy_cmd_valid, lane) && is_egress_phy(lane)) {
                const bool write = d.phy_cmd_op[lane] == phy_write;
                auto& f = write ? hbm_write : host_read;
                const auto cw = unpack<72>(d.phy_cmd_wcode[lane]);
                need(lane == export_lane && before(f.native_at) && f.phy_at == never && physical[lane] < 0
                    && d.phy_cmd_bank[lane] == 0 && d.phy_cmd_row[lane] == 0
                    && d.phy_cmd_col[lane] == export_column,
                    "actual egress PHY offer changed independent source geometry or had no paid native request");
                need(cw == (write ? media_secded(result_bytes()) : HbmCode{}),
                    "true WRITE used the wrong independently protected codeword or READ was noncanonical");
                if (bit(d.phy_cmd_ready, lane)) {
                    f.phy_at = cycles;
                    f.phy_token = d.phy_cmd_token[lane];
                    if (write) f.write_code = cw;
                }
            }
            const auto debt = egress_phy_debt(lane);
            if (debt && bit(d.phy_cpl_valid, lane)) {
                const bool write = debt == &hbm_write;
                need(physical[lane] < 0 && d.phy_cpl_token[lane] == debt->phy_token
                    && before(debt->phy_at) && debt->phy_due != never && cycles >= debt->phy_due
                    && bit(d.phy_cpl_error, lane) == (write && failed_write())
                    && unpack<72>(d.phy_cpl_rcode[lane]) == (write ? HbmCode{} : export_media[1]),
                    "actual egress return does not pay earlier original lane/token or read mutable backing");
                if (bit(d.phy_cpl_ready, lane)) {
                    debt->phy_pay = cycles;
                    if (write && !failed_write()) {
                        export_media[1] = debt->write_code;
                        ++backend_stores;
                    }
                }
            }
        }
        if (auto* debt = egress_native_return()) {
            const bool write = debt == &hbm_write;
            need(before(debt->phy_pay) && bool(d.native_rsp_write) == write
                && !d.native_rsp_corrected && bool(d.native_rsp_error) == (write && failed_write())
                && unpack<64>(d.native_rsp_data) == (write ? Beat{} : result_bytes()),
                "true native terminal not matched to earlier PHY completion or used incorrect data/type");
            if (d.native_rsp_ready) debt->native_pay = cycles;
        }
        if (d.eg_guard_rsp_valid) {
            const bool write = d.eg_guard_rsp_op == 1;
            auto& f = write ? hbm_write : host_read;
            need((write || d.eg_guard_rsp_op == 0) && before(f.guard_at) && before(f.native_pay)
                && f.guard_pay == never && d.eg_guard_rsp_tag == f.guard_tag && !d.eg_guard_rsp_corrected
                && bool(d.eg_guard_rsp_error) == (write && failed_write())
                && unpack<64>(d.eg_guard_rsp_data) == (write ? Beat{} : result_bytes()),
                "true window guard terminal changed debt, type, media error or data");
            if (d.eg_guard_rsp_ready) f.guard_pay = cycles;
        }
    }

    void export_control() {
        const bool pay_cfg = d.cfg_rsp_valid && d.cfg_rsp_ready;
        if (d.cfg_valid) {
            need(cfg_at == never && !d.window_installed && d.cfg_enable && d.cfg_allow_read && d.cfg_allow_write
                && d.cfg_window_base == export_addr && d.cfg_window_end == export_addr + 64
                && d.cfg_tag == config_tag, "stock native window did not receive the exact bounded grant");
            if (d.cfg_ready) cfg_at = cycles;
        }
        if (d.cfg_rsp_valid)
            need(before(cfg_at) && cfg_pay_at == never && d.cfg_rsp_tag == config_tag && d.cfg_rsp_status == 0
                && !d.window_installed, "invalid stock grant receipt or before true configuration acceptance");
        if (pay_cfg) cfg_pay_at = cycles;
        need(bool(d.window_installed) == before(cfg_pay_at), "fresh output window did not follow its earlier paid receipt");
        need(d.cmd_window_base == lo && d.cmd_window_end == hi, "production source range must be fixed and disjoint");

        const bool take = d.export_cmd_valid && d.export_cmd_ready;
        const bool aw = d.axi_awvalid && d.axi_awready;
        const bool w = d.axi_wvalid && d.axi_wready;
        const bool b = d.axi_bvalid && d.axi_bready;
        const bool exp = d.export_result_valid && d.export_result_ready;
        need(bool(d.eg_owner_export_take) == take && bool(d.eg_owner_aw_take) == aw
            && bool(d.eg_owner_w_take) == w && bool(d.eg_owner_b_take) == b && bool(d.eg_owner_rsp_take) == exp
            && bool(d.eg_owner_ld_take) == bool(d.result_ld_valid && d.result_ld_ready)
            && bool(d.eg_owner_ld_pay) == bool(d.result_ld_rsp_valid && d.result_ld_rsp_ready),
            "egress receipt counters differ from actual physical-model and stock AXI events");
        if (!before(result_pay_at)) {
            need(!d.export_cmd_ready && !d.result_ld_valid && !d.axi_awvalid && !d.axi_wvalid,
                "fresh export came from held unpaid or same-edge predecessor");
            if (d.export_cmd_valid) ++export_blocked;
        }
        if (d.export_cmd_valid)
            need(d.export_cmd_tag == export_tag && d.export_cmd_result_tag == compute_tag,
                "directed early export offer changed original generation lineage");
        if (take) {
            need(before(result_pay_at) && before(cfg_pay_at) && d.result_access && egress_at == never,
                "real export paid before original result or backed window");
            egress_at = cycles;
        }
        if (d.result_ld_valid)
            need(before(egress_at) && d.result_ld_tag == export_tag && !before(result_ld_take_at),
                "egress drove a TMEM read without earlier exact owned descriptor or repeated it");
        if (d.result_ld_rsp_valid)
            need(bool(d.result_ld_rsp_ready) == bool(d.export_ld_terminal_allow),
                "stock result LD did not respect its real terminal permit");
        if (d.axi_awvalid)
            need(before(result_ld_pay_at) && before(egress_at) && before(cfg_pay_at)
                && aw_at == never && d.axi_window_open
                && d.axi_awaddr == export_addr && d.axi_awid == export_tag && d.axi_awlen == 0
                && d.axi_awsize == 6 && d.axi_awburst == 1 && !d.axi_awlock,
                "stock bounded AW was neither the exact later owned export nor held behind paid LD");
        if (aw) aw_at = cycles;
        if (d.axi_wvalid)
            need(before(aw_at) && w_at == never && d.axi_write_pending && d.axi_wlast
                && d.axi_wstrb == ~Quad{0} && unpack<64>(d.axi_wdata) == captured_ld
                && captured_ld == result_bytes(), "actual one-beat W escaped earlier AW or substituted the paid TMEM tile");
        if (w) w_at = cycles;
        if (d.window_result_valid) {
            const bool write = d.window_result_op == 1;
            auto& win = write ? window_wr_at : window_rd_at;
            const auto& flight = write ? hbm_write : host_read;
            need((write || d.window_result_op == 0) && before(flight.guard_pay) && win == never
                && d.window_result_tag == (write ? 1u : 0u) && !d.window_result_corrected
                && d.window_result_status == (write && failed_write() ? 5u : 0u)
                && bool(d.eg_owner_window_take) == write,
                "native window terminal is not true paid original write/read or typed media result");
            win = cycles;
            if (write) window_seen = d.window_result_status;
        } else {
            need(!d.eg_owner_window_take, "egress booked a quiet window result");
        }
        if (prev_b_held) need(d.axi_bvalid, "actual held stock B withdrew");
        if (d.axi_bvalid) {
            need(before(window_wr_at) && before(hbm_write.phy_pay) && before(w_at) && b_at == never && d.axi_write_pending
                && d.axi_bid == export_tag && d.axi_bresp == (failed_write() ? 2u : 0u)
                && bool(d.axi_bready) == bool(d.export_b_terminal_allow), "stock B not exact old AXI ID/type or paid before native");
            if (b_offer_at == never) b_offer_at = cycles;
            if (b) {
                b_at = cycles;
                b_seen = d.axi_bresp;
            } else ++b_held;
        }
        prev_b_held = d.axi_bvalid && !d.axi_bready;
        if (before(hbm_write.phy_at) && hbm_write.phy_due == never) {
            need(hbm_write.phy_pay == never && !d.axi_bvalid && !d.export_result_valid
                && !d.export_published && !d.host_arready && export_media == export_initial,
                "offered-only real PHY WRITE affected backing or exposed result/host permit");
            ++write_wait;
        }
        if (prev_export_held) need(d.export_result_valid, "actual held result export withdrew");
        if (d.export_result_valid) {
            const unsigned status = failed_write() ? 2u : 0u;
            need(before(b_at) && before(window_wr_at) && before(result_ld_pay_at) && export_pay_at == never
                && d.export_result_tag == export_tag && d.export_result_source_tag == compute_tag
                && d.export_result_status == status && d.export_result_ld_paid && d.export_result_ld_status == 0
                && !d.export_result_ld_ecc_ce && !d.export_result_ld_ecc_ue
                && d.export_result_window_paid && d.export_result_window_status == window_seen
                && d.export_result_axi_b_paid && d.export_result_axi_bresp == b_seen,
                "export exposed unearned lineage, wrong WRITE/B status or missing paid LD/WRITE/B certificates");
            if (export_offer_at == never) export_offer_at = cycles;
            if (exp) {
                export_pay_at = cycles;
                result_status_seen = d.export_result_status;
            } else ++export_held;
        }
        prev_export_held = d.export_result_valid && !d.export_result_ready;
    }

    void host_control() {
        const bool open = !failed_write() && before(export_pay_at);
        need(bool(d.export_published) == open
            && bool(d.host_read_access) == (open && !before(host_ar_at)),
            "AXI host permission not registered behind paid successful egress, or consumed more than once");
        const bool ar = d.host_arvalid && d.host_arready;
        const bool r = d.host_rvalid && d.host_rready;
        need(ar == bool(d.axi_arvalid && d.axi_arready), "outer host AR bypassed/took different actual stock AR");
        if (!open) {
            need(!d.host_arready && !d.axi_arvalid && !d.host_rvalid && !d.axi_read_pending,
                "unpaid export, same-edge export pay or true WRITE failure exposed the host aperture");
            if (d.host_arvalid) ++host_blocked;
        }
        if (d.host_arvalid) {
            const bool again = before(host_ar_at);
            need(d.host_araddr == export_addr && d.host_arid == (again ? reject_host_id : host_id)
                && d.host_arlen == 0 && d.host_arsize == 6 && d.host_arburst == 1 && !d.host_arlock,
                "early held host AR lost original byte range/shape/ID");
            if (again) {
                need(!d.axi_arvalid && !d.host_arready, "a second host AR bypassed checked one-shot receipt");
                ++host_retry_held;
            }
        }
        if (ar) {
            need(open && host_ar_at == never && before(export_pay_at), "host AR before exact later public success");
            host_ar_at = cycles;
        }
        if (prev_host_r_held) need(d.host_rvalid, "genuine held host result withdrew");
        if (d.host_rvalid) {
            const auto payload = unpack<64>(d.host_rdata);
            need(before(host_ar_at) && before(host_read.phy_pay) && before(window_rd_at) && host_r_at == never
                && d.host_rid == host_id && d.host_rlast && d.host_rresp == 0 && d.axi_read_pending
                && payload == result_bytes() && payload == captured_ld && media_secded(payload) == export_media[1],
                "host terminal is not independent stored result/true RLAST or did not follow READ");
            if (host_r_offer_at == never) host_r_offer_at = cycles;
            if (r) {
                for (unsigned j = 0; j < 4; ++j) host_sentinel |= Word(payload[44+j]) << (8*j);
                host_r_at = cycles;
            } else ++host_r_held;
        }
        prev_host_r_held = d.host_rvalid && !d.host_rready;
    }

    void check_export_final() {
        need(before(cfg_pay_at) && before(result_pay_at) && before(egress_at) && before(result_ld_pay_at)
            && before(aw_at) && before(w_at) && before(hbm_write.guard_at) && before(hbm_write.native_at)
            && before(hbm_write.phy_at) && before(hbm_write.phy_pay) && before(hbm_write.native_pay)
            && before(hbm_write.guard_pay) && before(window_wr_at) && before(b_at) && before(export_pay_at)
            && cfg_at < cfg_pay_at && egress_at > result_pay_at && egress_at < result_ld_take_at
            && export_blocked >= hold && write_wait >= hold && b_held >= hold && export_held >= hold && host_blocked >= hold,
            "directed export chain did not hold or pay exactly measured native/writeback/AXI boundaries");
        need(export_media[0] == export_initial[0] && export_media[2] == export_initial[2]
            && code == source_initial && backend_stores == (failed_write() ? 0u : 1u),
            "modeled source or neighbor backing changed, or unqualified write committed");
        if (failed_write()) {
            need(!d.export_published && !d.host_read_access && d.host_arvalid && !d.host_arready
                && export_media == export_initial && host_ar_at == never && host_read.guard_at == never
                && host_read.native_at == never && host_read.phy_at == never && host_r_at == never
                && window_rd_at == never && result_status_seen == 2 && b_seen == 2 && window_seen == 5,
                "matched physical WRITE error altered protected model or allowed actual host access");
        } else {
            need(d.export_published && !d.host_read_access && before(host_ar_at) && before(host_read.guard_at)
                && before(host_read.native_at) && before(host_read.phy_at) && before(host_read.phy_pay)
                && before(host_read.native_pay) && before(host_read.guard_pay) && before(window_rd_at)
                && before(host_r_at) && host_r_held >= hold && host_retry_held >= hold
                && export_media[1] == hbm_write.write_code && export_media[1] == media_secded(result_bytes())
                && signed_tile_word(host_sentinel) == -21076 && result_status_seen == 0 && b_seen == 0 && window_seen == 0,
                "successful bounded host path did not pay actual protected media or return exact retained result");
        }
    }

'''

DRIVER_SHA = "577a5520d47fc1206f4bf77808122bd44f33015baac66b1ef8759a67b4480a37"
DRIVER_GIT = "6c23d536e82a489bf28b0aeaa0b18d147c180140"
DRIVER_NAME = "tb_guarded_gzip_tmem_i32_result_export.cpp"

RUN_EGRESS = r'''        until([&] { return export_offer_at != never || hbm_write.phy_at != never; },
            "new exact export never reached authentic PHY WRITE");
        need(hbm_write.phy_at != never && export_offer_at == never, "export result attempted to jump the actual PHY command");
        ticks(hold);
        need(write_wait >= hold && hbm_write.phy_pay == never && backend_stores == 0,
            "directed write did not remain physically outstanding");
        hbm_write.phy_due = cycles;
        until([&] { return b_offer_at != never; }, "stock B never followed actual matched WRITE");
        ticks(hold);
        need(b_held >= hold && b_at == never && export_offer_at == never,
            "held exact stock B allowed a premature type publication");
        d.export_b_terminal_allow = 1;
        until([&] { return b_at != never; }, "held exact stock B never paid");
        until([&] { return export_offer_at != never; }, "checked export terminal never offered");
        ticks(hold);
        need(export_held >= hold && export_pay_at == never && host_ar_at == never,
            "unpaid checked export was not held or gave inappropriate host access");
        d.export_result_ready = 1;
        until([&] { return export_pay_at != never; }, "actual held checked export never paid");
        d.export_result_ready = 0;
        if (failed_write()) {
            ticks(fail_hold);
        } else {
            until([&] { return host_ar_at != never; }, "later exact external AR never took eligible one-shot permission");
            d.host_arvalid = 0;
            until([&] { return host_read.phy_at != never; }, "host AR failed to issue independent modeled backing READ");
            ticks(hold);
            need(host_read.phy_pay == never && host_r_offer_at == never,
                "old result/transport was forwarded instead of waiting for actual independent PHY READ");
            host_read.phy_due = cycles;
            until([&] { return host_r_offer_at != never; }, "real host backing read result never offered");
            ticks(hold);
            need(host_r_held >= hold && host_r_at == never, "genuine stock R backpressure not observed");
            d.host_rready = 1;
            until([&] { return host_r_at != never; }, "held stock R never paid");
            d.host_rready = 0;
            d.host_arid = reject_host_id;
            d.host_arvalid = 1;
        }
        d.compute_cmd_tag = denied_tag;
        d.compute_cmd_valid = 1;
        ticks(hold);
        need(second_compute_held >= hold, "original one-shot compute accepted an independently offered later request");
        check_export_final();

'''

REPORT_EGRESS = r'''            << " cfg_at=" << report_cycle(cfg_at) << " cfg_pay_at=" << report_cycle(cfg_pay_at)
            << " egress_at=" << report_cycle(egress_at) << " export_blocked=" << export_blocked
            << " aw_at=" << report_cycle(aw_at) << " w_at=" << report_cycle(w_at)
            << " write_guard_at=" << report_cycle(hbm_write.guard_at) << " write_guard_pay_at=" << report_cycle(hbm_write.guard_pay)
            << " write_native_at=" << report_cycle(hbm_write.native_at) << " write_native_pay_at=" << report_cycle(hbm_write.native_pay)
            << " write_phy_at=" << report_cycle(hbm_write.phy_at) << " write_phy_pay_at=" << report_cycle(hbm_write.phy_pay)
            << " write_phy_token=" << report_cycle(hbm_write.phy_token) << " write_phy_held=" << write_wait
            << " window_write_at=" << report_cycle(window_wr_at) << " window_write_status=" << report_cycle(window_seen)
            << " b_offer_at=" << report_cycle(b_offer_at) << " b_at=" << report_cycle(b_at) << " b_resp=" << report_cycle(b_seen)
            << " b_held=" << b_held << " export_offer_at=" << report_cycle(export_offer_at)
            << " export_pay_at=" << report_cycle(export_pay_at) << " export_status=" << report_cycle(result_status_seen)
            << " export_held=" << export_held << " host_blocked=" << host_blocked
            << " host_ar_at=" << report_cycle(host_ar_at) << " host_guard_at=" << report_cycle(host_read.guard_at)
            << " host_native_at=" << report_cycle(host_read.native_at)
            << " host_phy_at=" << report_cycle(host_read.phy_at) << " host_phy_pay_at=" << report_cycle(host_read.phy_pay)
            << " host_phy_token=" << report_cycle(host_read.phy_token) << " window_read_at=" << report_cycle(window_rd_at)
            << " host_r_offer_at=" << report_cycle(host_r_offer_at) << " host_r_at=" << report_cycle(host_r_at)
            << " host_r_held=" << host_r_held << " host_retry_held=" << host_retry_held
            << " write_phy=" << (hbm_write.phy_at != never) << " readback_phy=" << (host_read.phy_at != never)
            << " backed_updates=" << backend_stores << " host_sentinel=" << signed_tile_word(host_sentinel)
            << " exact_source_and_canaries=1" << '\n';
'''


def project_driver(original):
    p = Projection(original, DRIVER_SHA, DRIVER_GIT)
    p.replace("Vtb_guarded_gzip_tmem_i32_writeback_top","V"+TARGET,2)
    p.replace("// One guarded gzip import, unchanged signed 4x4x8 computation, then a separate\n"
              "// verified result store and later readback on the same physical-model TMEM.\n",
              "// Independently scored guarded import and signed stock computation, through paid TMEM\n"
              "// result LD, protected modeled HBM WRITE, and a later genuine stock AXI readback.\n")
    p.replace("constexpr unsigned bank_mask = 0xff, hidden_bank = 0x80, compute_tag = 0x41, denied_tag = 0x42,\n"
              "                   read_tag_result = 0x58, retry_read_tag = 0x59;\n"
              "constexpr unsigned hold = 8, cut_hold = 40, cap = 2500;\n",
              "constexpr unsigned bank_mask = 0xff, compute_tag = 0x41, denied_tag = 0x42, export_tag = 0x63;\n"
              "constexpr unsigned config_tag = 0x9d, host_id = 0xac, reject_host_id = 0xad;\n"
              "constexpr unsigned export_addr = 0x340, export_beat = export_addr / 64, export_lane = 1, export_column = 6;\n"
              "constexpr unsigned hold = 8, fail_hold = 32, cap = 2500;\n"
              "static_assert(export_beat == 13 && export_beat % 2 == export_lane && export_beat / 2 == export_column);\n")
    p.replace("enum class Mode { Mounted, BadCrc, MissingResultCommit };","enum class Mode { Mounted, WriteMediaError };")
    p.replace("    unsigned denied_compute_samples = 0, second_compute_held = 0, denied_result_ld = 0, second_result_ld = 0;",
              "    unsigned denied_compute_samples = 0, second_compute_held = 0;")
    p.replace("    bool bad_crc() const { return mode == Mode::BadCrc; }\n"
              "    bool missing_result() const { return mode == Mode::MissingResultCommit; }\n"
              "    unsigned tag() const { return bad_crc() ? 0x9b : 0x71; }\n",
              "    unsigned tag() const { return 0x71; }\n\n"+EXPORT_MONITOR)
    p.replace("        if (bad_crc()) frame[82] ^= Byte{0x80};\n","")
    p.section("        auto good_footer = backing[2];\n","        unsigned cursor = src;\n",
              "        const std::array<Byte, 8> footer_good{{0xde, 0xca, 0x10, 0x58, 0x40, 0, 0, 0}};\n"
              "        for (unsigned j = 0; j < footer_good.size(); ++j)\n"
              "            need(backing[2][j] == footer_good[j], \"exact independently encoded gzip trailer changed\");\n")

    p.replace("                    payload = code[slices[i].beat() - first_beat];\n                }\n            }\n"
              "            pack(d.phy_cpl_rcode[lane], payload);\n",
              "                    payload = code[slices[i].beat() - first_beat];\n                }\n            }\n"
              "            if (auto* owned = egress_phy_debt(lane)) {\n"
              "                need(physical[lane] < 0, \"old source and egress cannot simultaneously own this modeled lane\");\n"
              "                if (cycles >= owned->phy_due) {\n"
              "                    d.phy_cpl_valid |= 1u << lane;\n"
              "                    d.phy_cpl_token[lane] = owned->phy_token;\n"
              "                    if (owned == &hbm_write) {\n"
              "                        if (failed_write()) d.phy_cpl_error |= 1u << lane;\n"
              "                    } else payload = export_media[1];\n"
              "                }\n"
              "            }\n"
              "            pack(d.phy_cpl_rcode[lane], payload);\n")
    p.replace("        if (d.native_req_valid) {\n            unsigned selected",
              "        if (d.native_req_valid && d.native_req_beat != export_beat) {\n            unsigned selected")
    p.replace("        if (d.native_rsp_valid) {\n            const unsigned i = one",
              "        if (d.native_rsp_valid && !egress_native_return()) {\n            const unsigned i = one")
    p.replace("            if (bit(d.phy_cmd_valid, lane)) {\n                need(d.phy_cmd_op[lane] != phy_write",
              "            if (bit(d.phy_cmd_valid, lane) && !is_egress_phy(lane)) {\n                need(d.phy_cmd_op[lane] != phy_write")
    p.replace("                    const unsigned beat = (((unsigned(d.phy_cmd_row[lane]) * 8 + d.phy_cmd_bank[lane]) * 64\n"
              "                        + d.phy_cmd_col[lane]) * 2) + lane;",
              "                    const unsigned beat = phy_beat(lane);")
    p.replace("            if (bit(d.phy_cpl_valid & d.phy_cpl_ready, lane)) {\n                need(physical[lane] >= 0",
              "            if (bit(d.phy_cpl_valid & d.phy_cpl_ready, lane) && !egress_phy_debt(lane)) {\n"
              "                need(physical[lane] >= 0")
    p.replace("d.gzip_rsp_status == (bad_crc() ? 5u : 0u)","d.gzip_rsp_status == 0u")
    p.replace("d.record_rsp_gzip_status == (bad_crc() ? 5u : 0u)","d.record_rsp_gzip_status == 0u")
    p.replace("(bad_crc() ? 2u : 0u)","0u")
    p.replace("(bad_crc() ? Beat{} : plain)","plain")
    p.replace("(!bad_crc() && before(public_pay_at)) ? 1u : 0u","before(public_pay_at) ? 1u : 0u")
    p.replace("d.routed_commit_valid[1] & ~(missing_result() ? hidden_bank : 0u)","d.routed_commit_valid[1]")
    p.replace("original import receipt changed or result writer lost more than one selected DV observation",
              "original import or computed writer lost a real protected observation")
    p.replace("bool(d.published) == (!bad_crc() && before(public_pay_at))","bool(d.published) == before(public_pay_at)")
    p.replace("(bad_crc() ? 1u : 0u)","0u")
    p.section("            if (bad_crc()) {\n                need(stores[0].take","            if (public_offer_at == never)",
              "            need(before(stores[0].ack) && before(stores[0].last_bank) && stores[0].mask == bank_mask\n"
              "                && stores[0].booked == bank_mask && stores[0].writes == lane_count,\n"
              "                \"public success escaped before paid stock ACK AND every physical bank write\");\n")
    p.replace("!bad_crc() && !missing_result() && before(tile_pay_at)","before(tile_pay_at)")
    for expr in ("phase < 2 && bit(d.owner_st_valid", "d.route_st_inflight && before(st.take)",
                 "(writes & st.mask) == 0", "before(public_pay_at) && d.published && compute_take_at"):
        p.replace("!bad_crc() && "+expr,expr)
    p.replace("            if (d.result_ld_valid) ++denied_result_ld;\n","")
    p.section("        if (before(result_ld_pay_at) && d.result_ld_valid) {\n","        if (d.ld_valid || d.native_ld_valid)",
              "        if (before(result_ld_pay_at))\n"
              "            need(!d.result_ld_valid, \"egress attempted another TMEM request after the one paid result LD\");\n")
    p.replace("d.stock_load_tag == read_tag_result && d.result_ld_tag == read_tag_result",
              "d.stock_load_tag == export_tag && d.result_ld_tag == export_tag")
    p.replace("d.result_ld_rsp_tag == read_tag_result","d.result_ld_rsp_tag == export_tag")
    p.replace("                result_sentinel = Word(d.result_ld_rsp_data[5] >> 32);\n",
              "                result_sentinel = Word(d.result_ld_rsp_data[5] >> 32);\n"
              "                for (unsigned b = 0; b < lane_count; ++b)\n"
              "                    for (unsigned j = 0; j < 8; ++j)\n"
              "                        captured_ld[b*8+j] = Byte(d.result_ld_rsp_data[b] >> (8*j));\n")
    p.replace("            source_transport();\n            source_streams();",
              "            source_transport();\n            export_transport();\n            source_streams();")
    p.replace("            writeback_result();\n","            writeback_result();\n            export_control();\n            host_control();\n")
    p.replace("explicit Sim(Mode run) : mode(run) { setup_fixture(); verify_products(); }",
              "explicit Sim(Mode run) : mode(run) { setup_fixture(); verify_products(); seed_egress_model(); }")
    p.replace("        d.cmd_window_base = lo;\n        d.cmd_window_end = hi;\n","")
    p.replace("        d.result_ld_valid = 0;\n        d.result_ld_tag = read_tag_result;\n        d.result_ld_rsp_ready = 0;\n",
              "        d.export_cmd_valid = 0;\n        d.export_cmd_tag = export_tag;\n        d.export_cmd_result_tag = compute_tag;\n"
              "        d.export_ld_terminal_allow = 0;\n        d.export_b_terminal_allow = 0;\n        d.export_result_ready = 0;\n"
              "        d.host_arvalid = 0;\n        d.host_araddr = export_addr;\n        d.host_arid = host_id;\n        d.host_arlen = 0;\n"
              "        d.host_arsize = 6;\n        d.host_arburst = 1;\n        d.host_arlock = 0;\n        d.host_rready = 0;\n")
    p.replace("        d.compute_cmd_valid = 1; // Held until real authorized pay or end of CRC negative.\n"
              "        d.result_ld_valid = 1;    // A genuine immutable early offer to the new outward gate.\n",
              "        d.compute_cmd_valid = 1; // Held across real import publication.\n"
              "        d.export_cmd_valid = 1;  // Immutable early offer across real older P146 result.\n"
              "        d.host_arvalid = 1;      // Independent real early host demand; not merely READY telemetry.\n")

    # Retain the complete actual compute/held producer sequence, not the old stand-alone test-only modes.
    old_start = "        if (bad_crc()) {\n            ticks(2 * hold);"
    old_cont = "            until([&] { return compute_take_at != never; },"
    old_end = "            const auto& out = stores[1];\n"
    common = p.text[p.text.index(old_cont):p.text.index(old_end)]
    common = "".join(line[4:] if line.startswith("    ") else line for line in common.splitlines(keepends=True))
    p.section(old_start,"        // The deliberately denied consumer keeps",common+'''        const auto& out = stores[1];
        until([&] { return out.ack != never && out.mask == bank_mask && out.booked == bank_mask; },
            "actual exact accepted result ST, all row4 writes and distinct ACK did not reconcile");
        need(stores[0].writes == lane_count && out.writes == lane_count
            && ld_bank_reads[0] == lane_count && ld_bank_returns[0] == lane_count,
            "original true import/operand or actual later result write accounting changed");
        until([&] { return result_offer_at != never; }, "fully verified real result store never exposed public receipt");
        ticks(hold);
        need(result_held >= hold && result_pay_at == never && !d.result_access && !d.result_ld_ready
            && result_ld_take_at == never && egress_at == never && host_ar_at == never,
            "a held unpaid real writeback receipt authorized row4 demand or host access");
        d.result_ready = 1;
        until([&] { return result_pay_at != never; }, "actual held output receipt never paid");
        d.result_ready = 0;
        until([&] { return egress_at != never; }, "later independently held exporter command never accepted");
        d.export_cmd_valid = 0;
        until([&] { return result_ld_offer_at != never; }, "actual row4 load never produced typed data");
        ticks(hold);
        need(result_ld_held >= hold && result_ld_pay_at == never && aw_at == never,
            "unpaid authentic row4 LD allowed fresh stock AW");
        d.export_ld_terminal_allow = 1;
        until([&] { return result_ld_pay_at != never; }, "held authentic row4 load never paid");
        need(ld_bank_reads[1] == lane_count && ld_bank_returns[1] == lane_count
            && signed_tile_word(result_sentinel) == -21076 && captured_ld == result_bytes(),
            "true data read lacks actual eight bank returns or independent signed witness");

'''+RUN_EGRESS)
    p.replace("        const char* suffix = bad_crc() ? \"bad_crc\" : missing_result() ? \"missing_result_commit\" : \"mounted\";\n"
              "        std::cout << \"PASS guarded_gzip_tmem_i32_writeback_\" << suffix",
              "        const char* suffix = failed_write() ? \"write_media_error\" : \"mounted\";\n"
              "        std::cout << \"PASS guarded_gzip_tmem_i32_result_export_\" << suffix")
    p.replace("            << \" gzip_status=\" << (bad_crc() ? 5 : 0) <<","            << \" gzip_status=0\" <<")
    p.replace("            << \" result_held=\" << result_held << \" result_ld_blocked=\" << denied_result_ld\n",
              "            << \" result_held=\" << result_held\n")
    p.replace("            << \" compute_retry_held=\" << second_compute_held << \" result_ld_retry_held=\" << second_result_ld\n",
              "            << \" compute_retry_held=\" << second_compute_held\n")
    p.replace("            << \" cut_hold=\" << (missing_result() ? cut_hold : 0) << '\\n';\n",REPORT_EGRESS)
    p.replace("        if (argc == 2 && std::string(argv[1]) == \"--bad-crc\") mode = Mode::BadCrc;\n"
              "        else if (argc == 2 && std::string(argv[1]) == \"--missing-result-commit\") mode = Mode::MissingResultCommit;\n"
              "        else if (argc != 1) throw std::runtime_error(\"usage: [--bad-crc|--missing-result-commit]\");\n",
              "        if (argc == 2 && std::string(argv[1]) == \"--write-media-error\") mode = Mode::WriteMediaError;\n"
              "        else if (argc != 1) throw std::runtime_error(\"usage: [--write-media-error]\");\n")
    p.replace("FAIL guarded_gzip_tmem_i32_writeback: ","FAIL guarded_gzip_tmem_i32_result_export: ")
    if any(word in p.text for word in ("bad_crc", "missing_result", "retry_read_tag", "hidden_bank")):
        raise ValueError("retired test flags leaked into the new exact harness")
    return p.finish()


def main():
    import argparse
    import json
    arg = argparse.ArgumentParser(description="Exact inverse-checked optional P147 DV composition")
    arg.add_argument("--board-source", type=Path, required=True)
    arg.add_argument("--cpp-source", type=Path, required=True)
    mode = arg.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--out-dir", type=Path)
    cfg = arg.parse_args()
    try:
        board = cfg.board_source.read_bytes()
        driver = cfg.cpp_source.read_bytes()
        files = {TARGET+".sv": project_board(board), DRIVER_NAME: project_driver(driver)}
        if cfg.out_dir:
            cfg.out_dir.mkdir(parents=False, exist_ok=False)
            for name,(data,_) in files.items():
                with (cfg.out_dir/name).open("xb") as f: f.write(data)
    except (OSError, ValueError) as exc:
        arg.exit(1, f"P147 fixture: {exc}\n")
    def receipt(data):
        sha, git = pins(data)
        return dict(sha256=sha, git_blob=git, bytes=len(data))
    print(json.dumps(dict(format_version=1, inverse_verified=True,
                          sources=dict(board=receipt(board),driver=receipt(driver)),
                          artifacts={n:dict(receipt(data),edits=edits) for n,(data,edits) in files.items()}),
                     sort_keys=True))


if __name__ == "__main__":
    main()

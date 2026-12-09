#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Source-bound passive and native fixtures for the P148 tensor job."""
import hashlib
from pathlib import Path
import re

BOARD_SHA = "c88e62ade88c0f380fc5cb02680e34b2e86c66d57c9a4edc17a9393979488ebd"
BOARD_GIT = "e3c293c14c294663375f7940343990f8add9f8bc"
DRIVER_SHA = "efe46f54c2ea55982c8a1c45d1434829e8f9785bd7cc15f0e5d321cdc53949a1"
DRIVER_GIT = "a82bb9f42b4f238ef9ddaac3c941648d081a6305"
BOARD_NAME = "tb_guarded_tensor_job_top.sv"
DRIVER_NAME = "tb_guarded_tensor_job.cpp"
PUBLIC = {
    "desc_valid": ("input",1), "desc_ready": ("output",1), "desc_source_tag": ("input",8),
    "desc_source_base": ("input",48), "desc_source_bytes": ("input",32), "desc_compute_tag": ("input",8),
    "desc_export_tag": ("input",8), "desc_rsp_valid": ("output",1), "desc_rsp_ready": ("input",1),
    "desc_rsp_source_tag": ("output",8), "desc_rsp_compute_tag": ("output",8), "desc_rsp_export_tag": ("output",8),
    "desc_rsp_status": ("output",3), "desc_rsp_stages_paid": ("output",3), "desc_rsp_import_status": ("output",3),
    "desc_rsp_compute_status": ("output",2), "desc_rsp_export_status": ("output",3),
    "descriptor_published": ("output",1), "busy": ("output",1), "parked": ("output",1),
}
EDGES = ("desc_take import_cmd_take import_rsp_take compute_cmd_take compute_rsp_take "
         "export_cmd_take export_result_take desc_rsp_take").split()
LEVELS = ("pipeline_host_arvalid pipeline_host_arready").split()
PERMITS = ("source_terminal_allow gzip_terminal_allow ld_terminal_allow array_terminal_allow tile_terminal_allow "
           "export_ld_terminal_allow export_b_terminal_allow").split()
ATTACHMENTS = ("protocol_fault host_arvalid host_arready host_araddr host_arid host_arlen host_arsize host_arburst "
               "host_arlock host_rvalid host_rready host_rid host_rdata host_rlast host_rresp phy_cmd_valid phy_cmd_ready "
               "phy_cmd_op phy_cmd_bank phy_cmd_row phy_cmd_col phy_cmd_token phy_cmd_wcode phy_cpl_valid phy_cpl_ready "
               "phy_cpl_token phy_cpl_rcode phy_cpl_error refresh_overdue phy_protocol_fault").split()
OLD_DRIVES = ("cmd_valid cmd_tag cmd_base cmd_bytes rsp_ready compute_cmd_valid compute_cmd_tag result_ready "
              "export_cmd_valid export_cmd_result_tag export_cmd_tag export_result_ready").split()


def pins(data):
    return (hashlib.sha256(data).hexdigest(),
            hashlib.sha1(f"blob {len(data)}\0".encode()+data).hexdigest())


class Projection:
    def __init__(self, ancestor, sha, git):
        if pins(ancestor) != (sha,git):
            raise ValueError("not the exact frozen P147 source")
        self.original = ancestor.decode("ascii")
        self.text = self.original
        self.edits = []
    def repl(self, old, new, count=1):
        if not old or self.text.count(old) != count:
            raise ValueError(f"nonexact anchor {self.text.count(old)}/{count}: {old[:100]!r}")
        if count == 1:
            at = self.text.index(old)
            self.text = self.text[:at]+new+self.text[at+len(old):]
            self.edits.append((at,old,new,1))
        else:
            if not new or new in self.text:
                raise ValueError(f"ambiguous global recovery for {old[:90]!r}")
            self.text = self.text.replace(old,new)
            self.edits.append((-1,old,new,count))
    def section(self, first, end, contents):
        if self.text.count(first) != 1 or self.text.count(end) != 1:
            raise ValueError(f"nonexact section {first!r} to {end!r}")
        begin,stop = self.text.index(first),self.text.index(end)
        if begin >= stop:
            raise ValueError(f"reversed section {first!r} to {end!r}")
        self.repl(self.text[begin:stop],contents)
    def seal(self):
        build=self.text
        for at,old,new,count in reversed(self.edits):
            if at < 0:
                if build.count(new) != count:
                    raise ValueError(f"bad global inverse for {new[:90]!r}")
                build=build.replace(new,old)
            else:
                if build[at:at+len(new)] != new:
                    raise ValueError("bad fixed offset inverse")
                build=build[:at]+old+build[at+len(new):]
        if build!=self.original:
            raise ValueError("inverse did not restore exact P147 source")
        return self.text.encode("ascii"),len(self.edits)


def port(name, direction, width):
    widthstr="" if width==1 else f"[{width-1}:0]"
    return f"    {direction:6} wire {widthstr:8} {name},\n"


def project_board(raw):
    p=Projection(raw,BOARD_SHA,BOARD_GIT)
    p.repl("// Verification-only passive shell for the protected TMEM result egress.\n",
           "// Verification-only passive shell for the autonomous guarded tensor-job descriptor.\n")
    p.repl("module tb_guarded_gzip_tmem_i32_result_export_top (", "module tb_guarded_tensor_job_top (")
    for name in OLD_DRIVES:
        lines=re.findall(r"(?m)^    input +wire[ \t]+(?:\[[^\]]+\][ \t]+)?"+name+r",$",p.text)
        if len(lines)!=1:
            raise ValueError(f"claimed old drive not uniquely present: {name}")
        p.repl(lines[0],re.sub(r"^    input +wire","    output wire",lines[0]))
    before="    output wire         cmd_valid,\n"
    p.repl(before,"".join(port(n,d,w) for n,(d,w) in PUBLIC.items())
           +"".join(port("job_"+n,"output",1) for n in EDGES)
           +"".join(port(n,"output",1) for n in LEVELS)+"\n"+before)
    # P147 already contains existing u_pipeline taps. Add just the new level
    # at that old fixture boundary and invert the byte-exact complete step.
    count=p.text.count("u_dut.")
    nested=p.text.replace("u_dut.","u_dut.u_pipeline.")
    if nested.count("u_dut.u_pipeline.")!=count:
        raise ValueError("unexpected nested P147 hierarchy")
    p.repl(p.text,nested)
    start="    VX_dxa_v2_guarded_gzip_tmem_i32_result_export_top u_dut (\n"
    stop="    assign cmd_window_base = u_dut.u_pipeline.u_pipeline.cmd_window_base;\n"
    old_rtl=p.text[p.text.index(start):p.text.index(stop)]
    matches=re.findall(r"(?m)^\s*\.([a-z][a-z0-9_]*)(?:\(([a-z][a-z0-9_]*)\))?,?$",old_rtl)
    if len(matches)!=87 or len(dict(matches))!=87:
        raise ValueError("not the expected original P147 87-port boundary")
    all_public=("clk reset".split()+list(PUBLIC)+PERMITS+ATTACHMENTS)
    if len(all_public)!=59 or len(set(all_public))!=59:
        raise ValueError("changing public P148 shape")
    inst=("    VX_dxa_v2_guarded_tensor_job_top u_dut (\n"
          +",\n".join("        ."+x for x in all_public)+"\n    );\n\n")
    children="\n".join(f"    assign {alias or n} = u_dut.u_pipeline.{n};"
                       for n,alias in matches if n not in all_public)
    owner="\n".join(f"    assign job_{n} = u_dut.u_job.{n};" for n in EDGES)
    levels="\n".join(f"    assign {n} = u_dut.u_pipeline.{n.removeprefix('pipeline_')};" for n in LEVELS)
    p.section(start,stop,inst+children+"\n"+owner+"\n"+levels+"\n\n")
    return p.seal()


DESC_MONITOR = r'''    unsigned desc_at = never, desc_offer_at = never, desc_pay_at = never, desc_held = 0;
    unsigned desc_retry_held = 0, import_cmd_held = 0, compute_cmd_held = 0, export_cmd_held = 0;
    unsigned inner_access_at = never, child_open_blocked = 0, child_ready_samples = 0, same_edge_blocked = 0;
    unsigned gzip_status_seen = never, job_status_seen = never, job_mask_seen = never;
    std::array<unsigned, 3> job_child_status{{never,never,never}};
    bool old_desc_held = false, old_import_cmd_held = false, old_compute_cmd_held = false, old_export_cmd_held = false;

    bool bad_crc() const { return mode == Mode::BadCrc; }
    bool successful_job() const { return !bad_crc() && !failed_write(); }

    void descriptor_progress() {
        const bool dt = d.desc_valid && d.desc_ready;
        const bool sr = d.desc_rsp_valid && d.desc_rsp_ready;
        const bool ic = d.cmd_valid && d.cmd_ready;
        const bool ir = d.rsp_valid && d.rsp_ready;
        const bool cc = d.compute_cmd_valid && d.compute_cmd_ready;
        const bool cr = d.result_valid && d.result_ready;
        const bool ec = d.export_cmd_valid && d.export_cmd_ready;
        const bool er = d.export_result_valid && d.export_result_ready;
        need(bool(d.job_desc_take) == dt && bool(d.job_desc_rsp_take) == sr
            && bool(d.job_import_cmd_take) == ic && bool(d.job_import_rsp_take) == ir
            && bool(d.job_compute_cmd_take) == cc && bool(d.job_compute_rsp_take) == cr
            && bool(d.job_export_cmd_take) == ec && bool(d.job_export_result_take) == er,
            "descriptor proof pulses differ from the actual matching stock exported edges");
        need((cmd_at == cycles) == ic && (public_pay_at == cycles) == ir
            && (compute_take_at == cycles) == cc && (result_pay_at == cycles) == cr
            && (egress_at == cycles) == ec && (export_pay_at == cycles) == er,
            "independent source/compute/export ledgers disagree with actual child debt");
        if (d.desc_valid) {
            const bool again = before(desc_at);
            need(d.desc_source_base == src && d.desc_source_bytes == frame.size()
                && d.desc_source_tag == (again ? later_source_tag : tag())
                && d.desc_compute_tag == (again ? later_compute_tag : compute_tag)
                && d.desc_export_tag == (again ? later_export_tag : export_tag),
                "the younger retained descriptor mutated, or the initial descriptor tuple changed");
            if (again) {
                need(!d.desc_ready && !dt, "a second real descriptor entered the one-shot profile");
                ++desc_retry_held;
            }
        }
        if (dt) {
            need(desc_at == never && !d.cmd_valid && !d.compute_cmd_valid && !d.export_cmd_valid,
                "descriptor capture was fictitious or a stock command bypassed its earlier capture");
            desc_at = cycles;
        }

        if (old_import_cmd_held) need(d.cmd_valid, "stalled real import command dropped");
        if (d.cmd_valid)
            need(before(desc_at) && !before(cmd_at) && d.cmd_tag == tag() && d.cmd_base == src
                && d.cmd_bytes == frame.size(), "descriptor-to-import command changed the retained valid tuple");
        old_import_cmd_held = d.cmd_valid && !d.cmd_ready;
        if (old_import_cmd_held) ++import_cmd_held;
        if (old_compute_cmd_held) need(d.compute_cmd_valid, "stalled real compute command dropped");
        if (d.compute_cmd_valid)
            need(!bad_crc() && before(public_pay_at) && d.published && !before(compute_take_at)
                && d.compute_cmd_tag == compute_tag, "uncharged import or overwritten descriptor authorized actual compute");
        old_compute_cmd_held = d.compute_cmd_valid && !d.compute_cmd_ready;
        if (old_compute_cmd_held) ++compute_cmd_held;
        if (old_export_cmd_held) need(d.export_cmd_valid, "stalled real export command dropped");
        if (d.export_cmd_valid)
            need(!bad_crc() && before(result_pay_at) && d.result_access && !before(egress_at)
                && d.export_cmd_tag == export_tag && d.export_cmd_result_tag == compute_tag,
                "uncharged compute or mutated descriptor authorized actual export");
        old_export_cmd_held = d.export_cmd_valid && !d.export_cmd_ready;
        if (old_export_cmd_held) ++export_cmd_held;

        if (bad_crc() && before(record_pay_at))
            need(!d.compute_cmd_valid && !d.export_cmd_valid && !d.result_valid && !d.export_result_valid
                && !d.st_req_valid && d.tmem_sram_write == 0 && d.tmem_sram_ld_read == 0
                && !d.axi_awvalid && !d.axi_wvalid && !d.eg_guard_req_valid,
                "a genuine paid bad-CRC source caused disallowed compute or storage traffic");
        if (old_desc_held) need(d.desc_rsp_valid, "already offered descriptor terminal was retracted");
        if (d.desc_rsp_valid) {
            const unsigned actual = unsigned(before(public_pay_at)) | (unsigned(before(result_pay_at)) << 1)
                                  | (unsigned(before(export_pay_at)) << 2);
            need(before(desc_at) && desc_pay_at == never && d.desc_rsp_stages_paid == actual
                && d.desc_rsp_stages_paid == (bad_crc() ? 1u : 7u)
                && d.desc_rsp_source_tag == tag() && d.desc_rsp_compute_tag == compute_tag
                && d.desc_rsp_export_tag == export_tag && d.desc_rsp_status == (bad_crc() ? 1u : failed_write() ? 3u : 0u)
                && d.desc_rsp_import_status == (bad_crc() ? 1u : 0u)
                && d.desc_rsp_compute_status == 0u && d.desc_rsp_export_status == (failed_write() ? 2u : 0u)
                && !d.descriptor_published,
                "outer descriptor result did not retain true prior paid children and captured exact lineage");
            if (desc_offer_at == never) desc_offer_at = cycles;
            if (sr) {
                desc_pay_at = cycles;
                job_status_seen = d.desc_rsp_status;
                job_mask_seen = d.desc_rsp_stages_paid;
                job_child_status = {d.desc_rsp_import_status,d.desc_rsp_compute_status,d.desc_rsp_export_status};
            } else ++desc_held;
        }
        old_desc_held = d.desc_rsp_valid && !d.desc_rsp_ready;
    }

'''

HOST_FENCE = r'''        const bool child_open = successful_job() && before(export_pay_at);
        const bool descriptor_open = successful_job() && before(desc_pay_at);
        need(bool(d.export_published) == child_open && bool(d.host_read_access) == (child_open && !before(host_ar_at))
            && bool(d.descriptor_published) == descriptor_open,
            "existing P147 permission confused with the new earlier-paid descriptor permission");
        if (d.host_read_access && inner_access_at == never) inner_access_at = cycles;
        const bool ar = d.host_arvalid && d.host_arready;
        const bool r = d.host_rvalid && d.host_rready;
        need(ar == bool(d.pipeline_host_arvalid && d.pipeline_host_arready)
            && ar == bool(d.axi_arvalid && d.axi_arready),
            "P148 outer, real P147 child and stock native AXI AR handshakes differ");
        if (!descriptor_open) {
            need(!d.host_arready && !d.pipeline_host_arvalid && !d.axi_arvalid
                && !d.host_rvalid && !d.axi_read_pending && host_read.guard_at == never && host_read.phy_at == never,
                "fresh host AR crossed an unpaid or failed outer descriptor");
            if (d.host_arvalid) {
                if (!child_open) ++host_blocked;
                else {
                    need(d.host_read_access && before(export_pay_at),
                        "independent earlier child permission not present before actual host handoff");
                    if (d.desc_rsp_valid) {
                        if (d.pipeline_host_arready) ++child_ready_samples;
                        if (d.desc_rsp_ready) ++same_edge_blocked;
                        else ++child_open_blocked;
                    }
                }
            }
        }
'''

RUN_DESC = r'''        until([&] { return desc_offer_at != never; }, "qualified descriptor terminal never offered");
        ticks(hold);
        need(desc_held >= hold && desc_pay_at == never && !d.descriptor_published
            && d.host_arvalid && !d.host_arready && !d.pipeline_host_arvalid && host_ar_at == never
            && (successful_job() ? child_open_blocked >= hold && d.host_read_access : !d.host_read_access),
            "outer held result failed the independent inner-ready permission and actual outer AR fence");
        d.desc_rsp_ready = 1;
        until([&] { return desc_pay_at != never; }, "genuinely held outer descriptor terminal never paid");
        d.desc_rsp_ready = 0;
        if (!successful_job()) {
            ticks(fail_hold);
        } else {
            need(same_edge_blocked == 1, "host AR was not demonstrably denied on actual descriptor pay edge");
            until([&] { return host_ar_at != never; }, "later exact outer host AR never took real stock permissions");
            d.host_arvalid = 0;
            until([&] { return host_read.phy_at != never; }, "actual host AR produced no independent modeled read");
            ticks(hold);
            need(host_read.phy_pay == never && host_r_offer_at == never,
                "an old cached result was exposed without the outstanding independent real PHY READ");
            host_read.phy_due = cycles;
            until([&] { return host_r_offer_at != never; }, "real memory refetch never offered the stock AXI R");
            ticks(hold);
            need(host_r_held >= hold && host_r_at == never && !d.host_read_access,
                "stock R did not survive real backpressure after consuming fresh read authority");
            d.host_rready = 1;
            until([&] { return host_r_at != never; }, "held original real R never paid");
            d.host_rready = 0;
            d.host_arid = reject_host_id;
            d.host_arvalid = 1;
            ticks(hold);
        }
        need(desc_retry_held >= hold && before(desc_at) && before(desc_pay_at) && before(public_pay_at)
            && job_status_seen == (bad_crc() ? 1u : failed_write() ? 3u : 0u)
            && job_mask_seen == (bad_crc() ? 1u : 7u) && bool(d.descriptor_published) == successful_job(),
            "one-shot descriptor lifetime or owned final terminal did not close as directed");
        if (bad_crc()) {
            need(before(cfg_pay_at) && gzip_status_seen == 5 && compute_take_at == never && result_pay_at == never
                && egress_at == never && result_ld_take_at == never && uop_take_at == never && array_pay_at == never
                && tile_pay_at == never && export_pay_at == never && stores[0].writes == 0 && stores[1].writes == 0
                && ld_bank_reads[0] == 0 && ld_bank_reads[1] == 0 && backend_stores == 0
                && hbm_write.phy_at == never && host_read.phy_at == never && host_ar_at == never && host_r_at == never
                && job_child_status[0] == 1 && export_media == export_initial && code == source_initial,
                "genuine readable bad CRC did not remain a paid import-only error before compute, storage and host");
        } else {
            check_export_final();
        }

'''


def project_driver(raw):
    p=Projection(raw,DRIVER_SHA,DRIVER_GIT)
    p.repl("Vtb_guarded_gzip_tmem_i32_result_export_top","Vtb_guarded_tensor_job_top",2)
    p.repl("// Independently scored guarded import and signed stock computation, through paid TMEM\n"
           "// result LD, protected modeled HBM WRITE, and a later genuine stock AXI readback.\n",
           "// One genuine immutable descriptor drives the existing protected chain and releases\n"
           "// stock AXI host readback only on its own precise, paid terminal.\n")
    p.repl("constexpr unsigned bank_mask = 0xff, compute_tag = 0x41, denied_tag = 0x42, export_tag = 0x63;\n",
           "constexpr unsigned bank_mask = 0xff, compute_tag = 0x41, export_tag = 0x63;\n"
           "constexpr unsigned later_source_tag = 0x72, later_compute_tag = 0x42, later_export_tag = 0x64;\n")
    p.repl("enum class Mode { Mounted, WriteMediaError };","enum class Mode { Mounted, BadCrc, WriteMediaError };")
    p.repl("    unsigned denied_compute_samples = 0, second_compute_held = 0;\n","")
    p.repl("    unsigned tag() const { return 0x71; }\n", "    unsigned tag() const { return bad_crc() ? 0x9b : 0x71; }\n\n"+DESC_MONITOR)
    p.repl("    unsigned export_blocked = 0, write_wait = 0, b_held = 0, export_held = 0, host_blocked = 0, host_r_held = 0;\n",
           "    unsigned write_wait = 0, b_held = 0, export_held = 0, host_blocked = 0, host_r_held = 0;\n")
    p.repl("            if (d.export_cmd_valid) ++export_blocked;\n","")
    p.repl("                \"directed early export offer changed original generation lineage\");",
           "                \"actual autonomous export offer changed saved generation lineage\");")
    p.section("        const bool open = !failed_write() && before(export_pay_at);\n","        if (d.host_arvalid) {\n"
              "            const bool again = before(host_ar_at);",HOST_FENCE)
    p.repl("            need(open && host_ar_at == never && before(export_pay_at), \"host AR before exact later public success\");",
           "            need(descriptor_open && child_open && host_ar_at == never && before(desc_pay_at),\n"
           "                \"host AR before separately paid outer descriptor success\");")
    p.repl("                && before(host_r_at) && host_r_held >= hold && host_retry_held >= hold\n",
           "                && before(host_r_at) && host_r_held >= hold && host_retry_held >= hold\n"
           "                && before(inner_access_at) && export_pay_at < inner_access_at && inner_access_at <= desc_pay_at\n"
           "                && desc_pay_at < host_ar_at && child_open_blocked >= hold && same_edge_blocked == 1\n")
    p.repl("            && export_blocked >= hold && write_wait >= hold && b_held >= hold && export_held >= hold && host_blocked >= hold,\n",
           "            && write_wait >= hold && b_held >= hold && host_blocked >= hold,\n")
    p.repl("        frame[83] = 64;\n", "        frame[83] = 64;\n        if (bad_crc()) frame[82] ^= Byte{0x80};\n")
    p.repl("        for (unsigned j = 0; j < footer_good.size(); ++j)\n"
           "            need(backing[2][j] == footer_good[j], \"exact independently encoded gzip trailer changed\");\n",
           "        for (unsigned j = 0; j < footer_good.size(); ++j)\n"
           "            need(backing[2][j] == (footer_good[j] ^ (bad_crc() && j == 3 ? 0x80 : 0)),\n"
           "                \"readable gzip control altered anything except its one exact CRC bit\");\n"
           "        auto clean_footer = backing[2];\n"
           "        if (bad_crc()) clean_footer[3] ^= Byte{0x80};\n"
           "        need((code[2] != media_secded(clean_footer)) == bad_crc(),\n"
           "            \"control did not independently protect its actual altered readable data\");\n")
    p.repl("                && d.gzip_rsp_status == 0u && d.gzip_raw_error == 0\n",
           "                && d.gzip_rsp_status == (bad_crc() ? 5u : 0u) && d.gzip_raw_error == 0\n")
    p.repl("            if (d.gzip_rsp_ready) gzip_pay_at = cycles;\n",
           "            if (d.gzip_rsp_ready) {\n"
           "                gzip_pay_at = cycles;\n"
           "                gzip_status_seen = d.gzip_rsp_status;\n"
           "            }\n")
    p.repl("                && d.record_rsp_tag == tag() && d.record_rsp_status == 0u\n",
           "                && d.record_rsp_tag == tag() && d.record_rsp_status == (bad_crc() ? 2u : 0u)\n")
    p.repl("                && d.record_rsp_gzip_valid && d.record_rsp_gzip_status == 0u\n",
           "                && d.record_rsp_gzip_valid && d.record_rsp_gzip_status == (bad_crc() ? 5u : 0u)\n")
    p.repl("                && unpack<64>(d.record_rsp_record) == plain,\n",
           "                && unpack<64>(d.record_rsp_record) == (bad_crc() ? Beat{} : plain),\n")
    p.repl("        const unsigned phase = before(result_pay_at) ? 2u : before(public_pay_at) ? 1u : 0u;\n",
           "        const unsigned phase = before(result_pay_at) ? 2u : (!bad_crc() && before(public_pay_at)) ? 1u : 0u;\n")
    p.repl("            need(phase < 2 && bit(d.owner_st_valid, phase) && stores[phase].take == never\n",
           "            need(!bad_crc() && phase < 2 && bit(d.owner_st_valid, phase) && stores[phase].take == never\n")
    p.repl("            need(d.route_st_inflight && before(st.take) && st.ack == never\n",
           "            need(!bad_crc() && d.route_st_inflight && before(st.take) && st.ack == never\n")
    p.repl("            need((writes & st.mask) == 0, \"an actual protected write repeated a bank\");\n",
           "            need(!bad_crc() && (writes & st.mask) == 0, \"protected write after CRC failure or a repeated bank\");\n")
    p.repl("        need(bool(d.published) == before(public_pay_at), \"public success became read-authoritative without earlier acceptance\");\n",
           "        need(bool(d.published) == (!bad_crc() && before(public_pay_at)),\n"
           "            \"verified child import authority did not follow its own previous matching accepted result\");\n")
    p.section("                && d.rsp_status == 0u, \"public import result preceded true checked outcome\");\n",
              "            if (public_offer_at == never) public_offer_at = cycles;\n",
              "                && d.rsp_status == (bad_crc() ? 1u : 0u),\n"
              "                \"real import result did not follow the exact checked identity/state\");\n"
              "            if (bad_crc())\n"
              "                need(stores[0].take == never && stores[0].ack == never && stores[0].mask == 0\n"
              "                    && stores[0].booked == 0 && !d.st_req_valid, \"paid bad CRC reached actual TMEM\");\n"
              "            else\n"
              "                need(before(stores[0].ack) && before(stores[0].last_bank) && stores[0].mask == bank_mask\n"
              "                    && stores[0].booked == bank_mask && stores[0].writes == lane_count,\n"
              "                    \"verified import escaped before matching ACK and all real protected bank writes\");\n")
    p.section("            if (d.compute_cmd_valid) ++denied_compute_samples;\n",
              "        if (compute_take) {","        }\n")
    p.repl("            need(before(public_pay_at) && d.published && compute_take_at == never\n",
           "            need(!bad_crc() && before(public_pay_at) && d.published && compute_take_at == never\n")
    p.repl("            need(before(tile_pay_at) && before(wb.ack) && before(wb.last_bank)\n",
           "            need(!bad_crc() && before(tile_pay_at) && before(wb.ack) && before(wb.last_bank)\n")
    p.repl("            export_control();\n            host_control();\n",
           "            export_control();\n            descriptor_progress();\n            host_control();\n")
    p.section("        d.cmd_valid = 0;\n        d.cmd_tag = tag();\n",
              "        d.host_arvalid = 0;\n        d.host_araddr = export_addr;\n",
              '''        d.desc_valid = 0;
        d.desc_source_tag = tag();
        d.desc_source_base = src;
        d.desc_source_bytes = frame.size();
        d.desc_compute_tag = compute_tag;
        d.desc_export_tag = export_tag;
        d.desc_rsp_ready = 0;
        d.source_terminal_allow = 0;
        d.gzip_terminal_allow = 0;
        d.ld_terminal_allow = 0;
        d.array_terminal_allow = 0;
        d.tile_terminal_allow = 0;
        d.export_ld_terminal_allow = 0;
        d.export_b_terminal_allow = 0;
''')
    p.section("        d.cmd_valid = 1;\n        d.compute_cmd_valid = 1;",
              "        until([&] { return tail_seen_at != never && out_bytes == plain.size(); },",
              '''        d.desc_valid = 1;
        d.host_arvalid = 1; // Original immutable host demand before either grant.
        until([&] { return desc_at != never; }, "first exact descriptor did not actually accept");
        d.desc_source_tag = later_source_tag;
        d.desc_compute_tag = later_compute_tag;
        d.desc_export_tag = later_export_tag;
        // The later legal descriptor is offered forever until case reset, not fabricated internally.
        until([&] { return cmd_at != never; }, "actual autonomous child import never accepted");
''')
    p.section("        until([&] { return public_offer_at != never; },",
              "        until([&] { return ld_held != 0; },",
              '''        until([&] { return public_pay_at != never; }, "actual original typed import did not pay the descriptor owner");
        if (!bad_crc()) {
        until([&] { return compute_take_at != never; }, "later autonomous compute after paid import did not accept");
''')
    p.section("        until([&] { return result_offer_at != never; },",
              "        until([&] { return result_ld_offer_at != never; },",
              '''        until([&] { return result_pay_at != never; }, "qualified computed TMEM result did not pay the job owner");
        until([&] { return egress_at != never; }, "autonomous exact later export command never took");
''')
    p.section("        until([&] { return export_offer_at != never; },",
              "        need(before(alloc_rsp_at) && before(cmd_at)",
              '''        until([&] { return export_pay_at != never; }, "actual checked export terminal never paid the job");
        }

'''+RUN_DESC)
    # Reindent the preserved true stock sequence inside the successful-source branch.
    begin='        if (!bad_crc()) {\n        until([&] { return compute_take_at != never; },'
    inner=p.text.index(begin)+len("        if (!bad_crc()) {\n")
    end=p.text.index('        }\n\n        until([&] { return desc_offer_at != never;',inner)
    stock=p.text[inner:end]
    p.repl(stock,"".join(("    "+line if line.strip() else line) for line in stock.splitlines(keepends=True)))
    p.repl("            && denied_compute_samples >= hold && reader[0] < 0 && reader[1] < 0 && physical[0] < 0 && physical[1] < 0,\n",
           "            && reader[0] < 0 && reader[1] < 0 && physical[0] < 0 && physical[1] < 0,\n")
    p.repl('        const char* suffix = failed_write() ? "write_media_error" : "mounted";\n'
           '        std::cout << "PASS guarded_gzip_tmem_i32_result_export_" << suffix\n',
           '        const char* suffix = bad_crc() ? "bad_crc" : failed_write() ? "write_media_error" : "mounted";\n'
           '        std::cout << "PASS guarded_tensor_job_" << suffix\n')
    p.repl('            << " gzip_status=0" << " footer_read_at=" << report_cycle(tail_seen_at)\n',
           '            << " gzip_status=" << report_cycle(gzip_status_seen) << " footer_read_at=" << report_cycle(tail_seen_at)\n')
    p.repl('            << " compute_blocked=" << denied_compute_samples << " compute_at=" << report_cycle(compute_take_at)\n',
           '            << " compute_at=" << report_cycle(compute_take_at)\n')
    p.repl('            << " compute_retry_held=" << second_compute_held\n',"")
    p.repl('            << " egress_at=" << report_cycle(egress_at) << " export_blocked=" << export_blocked\n',
           '            << " egress_at=" << report_cycle(egress_at)\n')
    p.repl('            << " exact_source_and_canaries=1" << \'\\n\';\n',
           '''            << " descriptor_at=" << report_cycle(desc_at) << " desc_offer_at=" << report_cycle(desc_offer_at)
            << " desc_pay_at=" << report_cycle(desc_pay_at) << " desc_held=" << desc_held
            << " desc_retry_held=" << desc_retry_held
            << " import_cmd_held=" << import_cmd_held << " compute_cmd_held=" << compute_cmd_held
            << " export_cmd_held=" << export_cmd_held << " inner_access_at=" << report_cycle(inner_access_at)
            << " child_open_blocked=" << child_open_blocked << " child_ready_samples=" << child_ready_samples
            << " same_edge_blocked=" << same_edge_blocked << " descriptor_status=" << report_cycle(job_status_seen)
            << " descriptor_paid_mask=" << report_cycle(job_mask_seen)
            << " descriptor_raw_import=" << report_cycle(job_child_status[0])
            << " descriptor_raw_compute=" << report_cycle(job_child_status[1])
            << " descriptor_raw_export=" << report_cycle(job_child_status[2])
            << " exact_source_and_canaries=1" << '\\n';
'''.replace("<< '\n';","<< '\\n';"))
    p.repl('        if (argc == 2 && std::string(argv[1]) == "--write-media-error") mode = Mode::WriteMediaError;\n'
           '        else if (argc != 1) throw std::runtime_error("usage: [--write-media-error]");\n',
           '        if (argc == 2 && std::string(argv[1]) == "--bad-crc") mode = Mode::BadCrc;\n'
           '        else if (argc == 2 && std::string(argv[1]) == "--write-media-error") mode = Mode::WriteMediaError;\n'
           '        else if (argc != 1) throw std::runtime_error("usage: [--bad-crc|--write-media-error]");\n')
    p.repl("FAIL guarded_gzip_tmem_i32_result_export: ","FAIL guarded_tensor_job: ")
    return p.seal()


def main():
    import argparse
    import json
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--board-source",type=Path,required=True)
    parser.add_argument("--cpp-source",type=Path,required=True)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check",action="store_true")
    mode.add_argument("--out-dir",type=Path)
    args=parser.parse_args()
    try:
        board,cpp=args.board_source.read_bytes(),args.cpp_source.read_bytes()
        projected={BOARD_NAME:project_board(board),DRIVER_NAME:project_driver(cpp)}
        if args.out_dir:
            args.out_dir.mkdir(parents=False,exist_ok=False)
            for name,(data,_) in projected.items():
                with (args.out_dir/name).open("xb") as dst:
                    dst.write(data)
    except (ValueError,OSError) as exc:
        parser.exit(1,f"P148 tensor job DV: {exc}\n")
    def receipt(data):
        sha,git=pins(data)
        return dict(sha256=sha,git_blob=git,bytes=len(data))
    print(json.dumps(dict(format_version=1,inverse_verified=True,
                          sources=dict(board=receipt(board),driver=receipt(cpp)),
                          artifacts={n:dict(receipt(data),edits=edits) for n,(data,edits) in projected.items()}),
                     sort_keys=True))


if __name__=="__main__":
    main()

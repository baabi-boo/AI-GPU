#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project only audited warm lifecycle seams from immutable cold stock."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

SEED=Path("hw/rtl/dxa/v2/VX_dxa_v2_b2_descriptor_media_seed_owner.sv")
SEED_SHA="ab5adc1c7044825540edf5fa77e40f465571cbd289fa886d93a9aa15e222da90"
SEED_EDITS=(
    ("    input  wire read_window_open,\n",
     """    input  wire read_window_open,
    // A separately owned, paid P38 revoke is the only warm path to FEED.
    input  wire warm_close_scope,
    input  wire warm_start_valid,
    output wire warm_start_ready,
    input  wire [31:0] warm_start_epoch,
"""),
    ("    localparam logic [1:0] WRITE = 2'd1;\n",
     """    if (META_BASE != 64'h8000 || WR_CFG_TAG != 8'had
        || RD_CFG_TAG != 8'hae || WR_TAG_BASE != 8'hb0)
        begin : g_warm_geometry
        initial $fatal(1, "P186 requires the fixed protected metadata aperture and cold tag profile");
    end

    localparam logic [1:0] WRITE = 2'd1;
"""),
    ("    logic wr_installed_q, rd_installed_q;\n",
     "    logic wr_installed_q, rd_installed_q;\n    logic warmed_q;\n"),
    ("    wire [7:0] current_write_tag = WR_TAG_BASE | 8'(index_q[1:0]);\n",
     """    wire [7:0] scoped_read_tag = warmed_q ? 8'hb4 : RD_CFG_TAG;
    wire [7:0] scoped_write_base = warmed_q ? 8'hc0 : WR_TAG_BASE;
    wire [7:0] current_write_tag = scoped_write_base | 8'(index_q[1:0]);
"""),
    ("    assign rd_cfg_tag = RD_CFG_TAG;\n","    assign rd_cfg_tag = scoped_read_tag;\n"),
    ("(state_q == RD_CFG_WAIT) && (rd_cfg_rsp_tag === RD_CFG_TAG)",
     "(state_q == RD_CFG_WAIT) && (rd_cfg_rsp_tag === scoped_read_tag)"),
    ("    wire open_bad = (read_window_open !== rd_installed_q);\n",
     """    wire warm_close_owned = (state_q == ACTIVE) && !warmed_q && (warm_close_scope === 1'b1);
    // During owner-directed revoke, a real stock window may close
    // before the separate native revoke receipt pays. Only the external
    // registered lifecycle owner can hold this narrow ACTIVE exception.
    wire open_bad = (read_window_open !== rd_installed_q)
        && !(warm_close_owned && (read_window_open === 1'b0));
"""),
    ("    wire seed_take = seed_ready && (seed_valid === 1'b1);\n",
     """    assign warm_start_ready = live && warm_close_owned && !fault_active
        && wr_installed_q && rd_installed_q && (read_window_open === 1'b0)
        && known(^warm_start_epoch) && (warm_start_epoch > epoch_q);
    wire warm_take = warm_start_ready && (warm_start_valid === 1'b1);
    wire seed_take = seed_ready && (seed_valid === 1'b1);
"""),
    ("    assign activated = live && (state_q == ACTIVE) && all_earned && !fault_active;\n",
     "    assign activated = live && (state_q == ACTIVE) && all_earned && !fault_active && !warm_close_owned;\n"),
    ("            state_q <= COLD;\n",
     "            state_q <= COLD;\n            warmed_q <= 1'b0;\n"),
    ("                ACTIVE: if (fault_active)\n                    state_q <= PARK;\n",
     """                ACTIVE: begin
                    if (fault_active)
                        state_q <= PARK;
                    else if (warm_take) begin
                        // The original writer grant remains installed.
                        // No bank contents are changed by setting up a
                        // new epoch; only real accepted writes do that.
                        epoch_q <= warm_start_epoch;
                        warmed_q <= 1'b1;
                        index_q <= '0;
                        mask_q <= '0;
                        seed_q <= '0;
                        status_q <= OK;
                        rd_installed_q <= 1'b0;
                        state_q <= FEED;
                    end
                end
"""),
    ("        !(write_pay && write_okay) |=> $stable({mask_q, index_q}));",
     "        !(write_pay && write_okay) && !warm_take |=> $stable({mask_q, index_q}));"),
)


BANK=Path("hw/rtl/dxa/v2/VX_dxa_v2_b2_banked_descriptor_queue.sv")
BANK_SHA="0215bf468915c3da19cfa66e9e877f78c6c4226cce5946260c3a09fa1fd00e3e"
WARM_PORTS="""    input wire rotate_valid,
    output wire rotate_ready,
    input wire [31:0] rotate_from_epoch, rotate_to_epoch,
    output wire rotate_rsp_valid,
    input wire rotate_rsp_ready,
    output wire [31:0] rotate_rsp_from_epoch, rotate_rsp_to_epoch,
    output wire [3:0] rotate_rsp_status, rotate_rsp_paid_mask,
    output wire rotate_rsp_revoke_paid, rotate_rsp_install_paid,
    output wire page_active,
    output wire [31:0] page_epoch,
    input wire [31:0] ingest_page_epoch,
"""
LIFECYCLE="""    wire seed_media_active, seed_media_busy, seed_media_parked;
    wire seed_rsp_valid_internal, seed_rsp_ready_internal;
    wire [31:0] seed_rsp_epoch_internal;
    wire [3:0] seed_rsp_status_internal, seed_rsp_paid_mask_internal;
    wire seed_rsp_wr_paid_internal, seed_rsp_rd_paid_internal;
    logic is_warm_q;
    wire warm_start_valid, warm_start_ready;
    wire [31:0] warm_start_epoch;
    wire warm_start_take = warm_start_valid && warm_start_ready;
    always_ff @(posedge clk) begin
        if (reset) is_warm_q <= 1'b0;
        else if (warm_start_take) is_warm_q <= 1'b1;
    end

    wire seed_rd_valid, seed_rd_ready, seed_rd_enable;
    wire seed_rd_allow_read, seed_rd_allow_write;
    wire [31:0] seed_rd_base, seed_rd_end;
    wire [7:0] seed_rd_tag;
    wire seed_rd_rsp_valid, seed_rd_rsp_ready;

    wire revoke_owner, old_close_scope;
    wire revoke_valid, revoke_ready, revoke_enable;
    wire revoke_allow_read, revoke_allow_write;
    wire [31:0] revoke_base, revoke_end;
    wire [7:0] revoke_tag;
    wire revoke_rsp_valid, revoke_rsp_ready;
    assign rd_cfg_valid = revoke_owner ? revoke_valid : seed_rd_valid;
    assign rd_cfg_enable = revoke_owner ? revoke_enable : seed_rd_enable;
    assign rd_cfg_allow_read = revoke_owner ? revoke_allow_read : seed_rd_allow_read;
    assign rd_cfg_allow_write = revoke_owner ? revoke_allow_write : seed_rd_allow_write;
    assign rd_cfg_window_base = revoke_owner ? revoke_base : seed_rd_base;
    assign rd_cfg_window_end = revoke_owner ? revoke_end : seed_rd_end;
    assign rd_cfg_tag = revoke_owner ? revoke_tag : seed_rd_tag;
    assign revoke_ready = revoke_owner && rd_cfg_ready;
    assign seed_rd_ready = !revoke_owner && rd_cfg_ready;
    assign revoke_rsp_valid = revoke_owner && rd_cfg_rsp_valid;
    assign seed_rd_rsp_valid = !revoke_owner && rd_cfg_rsp_valid;
    assign rd_cfg_rsp_ready = revoke_owner ? revoke_rsp_ready : seed_rd_rsp_ready;

    wire rollover_busy, rollover_parked, rollover_fault, rotate_activate_fire;
    wire rollover_seed_terminal_ready;
    wire original_fault = bank_fault || seed_fault || active_policy_fault
                       || ingress_protocol_fault || protocol_fault;
    wire binder_fault, old_page_booked, old_page_drained;
    wire [31:0] old_page_epoch;
    wire true_cold_activate = activate_fire && !is_warm_q;
    wire open_fresh = ingress_enabled && page_active && read_window_open
                   && !metadata_protocol_fault && (ingest_page_epoch === page_epoch);
    wire ingest_ready_inner;
    assign ingest_ready = open_fresh && ingest_ready_inner;

    assign boot_rsp_valid = seed_rsp_valid_internal && !is_warm_q;
    assign boot_rsp_epoch = boot_rsp_valid ? seed_rsp_epoch_internal : '0;
    assign boot_rsp_status = boot_rsp_valid ? seed_rsp_status_internal : '0;
    assign boot_rsp_paid_mask = boot_rsp_valid ? seed_rsp_paid_mask_internal : '0;
    assign boot_rsp_write_cfg_paid = boot_rsp_valid && seed_rsp_wr_paid_internal;
    assign boot_rsp_read_cfg_paid = boot_rsp_valid && seed_rsp_rd_paid_internal;
    assign seed_rsp_ready_internal = is_warm_q ? rollover_seed_terminal_ready : boot_rsp_ready;
    assign metadata_activated = page_active && seed_media_active;
    assign metadata_busy = seed_media_busy || rollover_busy;
    assign metadata_parked = seed_media_parked || rollover_parked || binder_fault;
    // Independent faults do not feed their own registered diagnostics.
    assign metadata_protocol_fault = bank_fault || seed_fault || active_policy_fault
                                  || binder_fault || rollover_fault;

    VX_dxa_v2_b2_metadata_old_drain #(.AXI_ID_W(HOST_ID_W)) old_drain (
        .clk,.reset,.cold_activate_fire(true_cold_activate),.cold_activate_epoch(seed_rsp_epoch_internal),
        .warm_seed_start_fire(warm_start_take),.independent_fault(original_fault),
        .old_ingest_fire(ingest_valid && ingest_ready),.old_ingest_ticket(ingest_ticket),
        .old_ingest_epoch(ingest_epoch),.old_ingest_tag(ingest_tag),
        .ingest_terminal_fire(ingest_rsp_valid && ingest_rsp_ready),
        .ingest_terminal_ticket(ingest_rsp_ticket),.ingest_terminal_epoch(ingest_rsp_epoch),
        .ingest_terminal_tag(ingest_rsp_tag),
        .ingest_terminal_good(ingest_rsp_status === 4'd0 &&
                              ingest_rsp_meta_beats === 2'd2 && ingest_rsp_stage_paid === 1'b1),
        .ingest_terminal_visible(ingest_rsp_valid),
        .host_terminal_fire(host_valid && host_ready),.host_terminal_ticket(host_ticket),
        .host_terminal_epoch(host_epoch),.host_terminal_tag(host_tag),
        .host_terminal_reusable(host_success === 1'b1 && host_first_bresp === 2'd0
                               && host_second_bresp === 2'd0 && host_report.lease_protocol_fault === 1'b0),
        .host_terminal_visible(host_valid),
        .metadata_ar_fire(axi_arvalid && axi_arready),.metadata_ar_id(axi_arid),
        .metadata_ar_one(axi_arlen === 8'd0),.metadata_ar_visible(axi_arvalid),
        .metadata_r_fire(axi_rvalid && axi_rready),.metadata_r_id(axi_rid),
        .metadata_r_clean_last(axi_rresp === 2'd0 && axi_rlast === 1'b1),.metadata_r_visible(axi_rvalid),
        .staged(staged_tail),.qualified(qualified_tail),.retired(retired_tail),.slots(slot_live),
        .dispatch_owed,.queue_busy(busy),.old_page_booked,.old_page_drained,.old_page_epoch,
        .protocol_fault(binder_fault)
    );

    VX_dxa_v2_b2_metadata_rollover_ctl lifecycle (
        .clk,.reset,.independent_fault(original_fault || binder_fault),.read_window_open,
        .cold_activate_fire(true_cold_activate),.cold_activate_epoch(seed_rsp_epoch_internal),
        .old_page_booked,.old_page_drained,.old_page_epoch,
        .rotate_valid,.rotate_ready,.rotate_from_epoch,.rotate_to_epoch,
        .rd_cfg_valid(revoke_valid),.rd_cfg_ready(revoke_ready),.rd_cfg_enable(revoke_enable),
        .rd_cfg_allow_read(revoke_allow_read),.rd_cfg_allow_write(revoke_allow_write),
        .rd_cfg_window_base(revoke_base),.rd_cfg_window_end(revoke_end),.rd_cfg_tag(revoke_tag),
        .rd_cfg_rsp_valid(revoke_rsp_valid),.rd_cfg_rsp_ready(revoke_rsp_ready),
        .rd_cfg_rsp_tag,.rd_cfg_rsp_status,
        .seed_start_valid(warm_start_valid),.seed_start_ready(warm_start_ready),
        .seed_start_epoch(warm_start_epoch),.seed_rsp_valid(is_warm_q && seed_rsp_valid_internal),
        .seed_rsp_ready(rollover_seed_terminal_ready),.seed_rsp_epoch(seed_rsp_epoch_internal),
        .seed_rsp_status(seed_rsp_status_internal),.seed_rsp_paid_mask(seed_rsp_paid_mask_internal),
        .seed_rsp_write_cfg_paid(seed_rsp_wr_paid_internal),.seed_rsp_read_cfg_paid(seed_rsp_rd_paid_internal),
        .rotate_rsp_valid,.rotate_rsp_ready,.rotate_rsp_from_epoch,.rotate_rsp_to_epoch,
        .rotate_rsp_status,.rotate_rsp_paid_mask,.rotate_rsp_revoke_paid,.rotate_rsp_install_paid,
        .page_active,.page_epoch,.rotate_activate_fire,
        .owns_rd_revoke(revoke_owner),.old_read_close_scope(old_close_scope),
        .busy(rollover_busy),.parked(rollover_parked),.protocol_fault(rollover_fault)
    );
    `UNUSED_VAR(rotate_activate_fire)
"""
BANK_EDITS=(
    ("    input wire ingress_enabled,\n", WARM_PORTS+"    input wire ingress_enabled,\n"),
    ("""    assign metadata_protocol_fault = bank_fault || seed_fault || active_policy_fault;
    `UNUSED_VAR (activate_fire)
""",LIFECYCLE),
    ("""        .boot_rsp_valid, .boot_rsp_ready, .boot_rsp_epoch, .boot_rsp_status, .boot_rsp_paid_mask,
        .boot_rsp_write_cfg_paid, .boot_rsp_read_cfg_paid,
        .activate_fire, .activated(metadata_activated), .busy(metadata_busy), .parked(metadata_parked),""",
     """        .boot_rsp_valid(seed_rsp_valid_internal),.boot_rsp_ready(seed_rsp_ready_internal),
        .boot_rsp_epoch(seed_rsp_epoch_internal),.boot_rsp_status(seed_rsp_status_internal),
        .boot_rsp_paid_mask(seed_rsp_paid_mask_internal),.boot_rsp_write_cfg_paid(seed_rsp_wr_paid_internal),
        .boot_rsp_read_cfg_paid(seed_rsp_rd_paid_internal),.warm_close_scope(old_close_scope),
        .warm_start_valid,.warm_start_ready,.warm_start_epoch,
        .activate_fire,.activated(seed_media_active),.busy(seed_media_busy),.parked(seed_media_parked),"""),
    ("""        .rd_cfg_valid, .rd_cfg_ready, .rd_cfg_enable, .rd_cfg_allow_read, .rd_cfg_allow_write,
        .rd_cfg_window_base, .rd_cfg_window_end, .rd_cfg_tag, .rd_cfg_rsp_valid, .rd_cfg_rsp_ready,
        .rd_cfg_rsp_tag, .rd_cfg_rsp_status,""",
     """        .rd_cfg_valid(seed_rd_valid),.rd_cfg_ready(seed_rd_ready),.rd_cfg_enable(seed_rd_enable),
        .rd_cfg_allow_read(seed_rd_allow_read),.rd_cfg_allow_write(seed_rd_allow_write),
        .rd_cfg_window_base(seed_rd_base),.rd_cfg_window_end(seed_rd_end),.rd_cfg_tag(seed_rd_tag),
        .rd_cfg_rsp_valid(seed_rd_rsp_valid),.rd_cfg_rsp_ready(seed_rd_rsp_ready),
        .rd_cfg_rsp_tag,.rd_cfg_rsp_status,"""),
    (".ingress_enabled(ingress_enabled && metadata_activated && read_window_open && !metadata_protocol_fault),",
     ".ingress_enabled(open_fresh),"),
    ("        .ingest_valid, .ingest_ready, .ingest_ticket, .ingest_epoch,",
     "        .ingest_valid(ingest_valid && open_fresh),.ingest_ready(ingest_ready_inner),.ingest_ticket,.ingest_epoch,"),
)


BOARD=Path("tb_p165_banked_descriptor_queue_top.sv")
BOARD_SHA="65f0456a19086e3404bd46c762ce1da51b72a6a1811358c334d3130b38408519"
BOARD_EDITS=(
    ("    input wire boot_valid,",
     WARM_PORTS+"""    output wire [7:0] p186_rd_cfg_tag,
    output wire [1:0] p186_rd_cfg_status,
    input wire boot_valid,"""),
    ("#(.DE_HISTORY_BYTES(512), .HOST_ID(6'h19)) u_banked (",
     """#(.DE_HISTORY_BYTES(512), .HOST_ID(6'h19)) u_banked (
        .rotate_valid,.rotate_ready,.rotate_from_epoch,.rotate_to_epoch,
        .rotate_rsp_valid,.rotate_rsp_ready,.rotate_rsp_from_epoch,.rotate_rsp_to_epoch,
        .rotate_rsp_status,.rotate_rsp_paid_mask,.rotate_rsp_revoke_paid,.rotate_rsp_install_paid,
        .page_active,.page_epoch,.ingest_page_epoch,"""),
    ("    assign metadata_rd_cfg_paid = u_banked.rd_cfg_rsp_valid && u_banked.rd_cfg_rsp_ready;",
     """    assign metadata_rd_cfg_paid = u_banked.rd_cfg_rsp_valid && u_banked.rd_cfg_rsp_ready;
    assign p186_rd_cfg_tag = metadata_rd_cfg_paid ? u_banked.rd_cfg_rsp_tag : u_banked.rd_cfg_tag;
    assign p186_rd_cfg_status = u_banked.rd_cfg_rsp_status;"""),
)


def digest(raw):
    return sha256(raw).hexdigest()


def checked_edit(text, old, new):
    if text.count(old)!=1:
        raise ValueError(f"unbound fixed edit {old[:64]!r}")
    return text.replace(old,new,1)


def project(src, out, role, expected, edits):
    raw=(src/role).read_bytes()
    if digest(raw)!=expected:
        raise ValueError(f"immutable original source mismatch {role}")
    text=raw.decode()
    for a,b in edits:text=checked_edit(text,a,b)
    restored=text
    for a,b in reversed(edits):restored=checked_edit(restored,b,a)
    if restored.encode()!=raw:
        raise ValueError(f"non-reversible projection {role}")
    new=text.encode()
    f=out/role;f.parent.mkdir(parents=True,exist_ok=True)
    with f.open("xb") as fd:fd.write(new)
    return dict(original_sha256=expected,projected_sha256=digest(new))


def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("--source-root",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--p165-board",type=Path)
    a=p.parse_args()
    src=a.source_root.resolve(strict=True);out=a.out.resolve()
    if out.is_relative_to(src):raise ValueError("projection must be out of source")
    out.mkdir()
    roles={path.as_posix():project(src,out,path,key,edits)
           for path,key,edits in ((SEED,SEED_SHA,SEED_EDITS),(BANK,BANK_SHA,BANK_EDITS))}
    if a.p165_board is not None:
        board=a.p165_board.resolve(strict=True)
        if board.name!=BOARD.name:raise ValueError("unexpected exact P165 board basename")
        roles[BOARD.as_posix()]=project(board.parent,out,BOARD,BOARD_SHA,BOARD_EDITS)
    with (out/"projection.json").open("x") as f:
        json.dump(roles,f,sort_keys=True,indent=2)
        f.write("\n")


if __name__=="__main__":
    main()

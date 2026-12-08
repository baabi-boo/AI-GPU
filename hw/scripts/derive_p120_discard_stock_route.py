#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the pinned audited stock path for an optional paid discard."""
import argparse
from hashlib import sha256
from pathlib import Path
import json

SUFFIX = '_failure_discard'
SCHED = 'VX_scheduler'
CORE = 'VX_core_guarded_role'
ISLAND = 'VX_dxa_v2_guarded_role_island'
TILE = 'VX_dxa_v2_rv64_guarded_role_pair_tile'
TOP = 'VX_dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile'
BOARD = 'tb_dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile_top'
BOARD_OUT = BOARD.removesuffix('_top') + SUFFIX + '_top'
PINS = {
    SCHED: '2159b76059f0f6c124540df8fc712255b55e79eb7e29ea64462aee04660c5875',
    CORE: '9559ab33fc39c0bebd18784a05cc86b4ae32be1207afdc351428315253aafb3a',
    ISLAND: 'f561542253ed1dc9b9e303164f6c8de9d7d02bd60a13a34fc5aa0c04366bf170',
    TILE: '570e426f347a65f425d1554c875a786254a523ee40e69e21a8529f9c1616ed2c',
    TOP: '49ec97dd8f2b8c8232ad70d81539e8e703494d032187715ca3f04755655f9775',
    BOARD: '7d0dbf0cddaf67601b4650749a7c534473d60b429dcfc2684be5380a4602645c',
}
LOWER = (
    ('input', '', 'discard_scope_live'),
    ('input', '', 'discard_valid'),
    ('output', '', 'discard_ready'),
    ('input', '[31:0]', 'discard_group_epoch'),
    ('input', '[1:0]', 'discard_role'),
    ('input', '[31:0]', 'discard_member_seq'),
    ('input', '[BAR_ADDR_W-1:0]', 'discard_bar_slot'),
    ('input', '', 'discard_bar_phase'),
    ('output', '', 'discard_ack_valid'),
    ('input', '', 'discard_ack_ready'),
    ('output', '[31:0]', 'discard_ack_group_epoch'),
    ('output', '[1:0]', 'discard_ack_role'),
    ('output', '[31:0]', 'discard_ack_member_seq'),
    ('output', '[BAR_ADDR_W-1:0]', 'discard_ack_bar_slot'),
    ('output', '', 'discard_ack_bar_phase'),
    ('output', '[1:0]', 'discard_ack_status'),
    ('output', '', 'discard_ack_state_write'),
    ('output', '', 'discard_ack_phase_unchanged'),
    ('output', '', 'discard_ack_wake'),
    ('output', '', 'discard_probe_fire'),
    ('output', '', 'discard_state_fire'),
)
RESULT = (
    ('output', '', 'result_valid'),
    ('input', '', 'result_ready'),
    ('output', '[31:0]', 'result_group_epoch'),
    ('output', '[1:0]', 'result_role'),
    ('output', '[31:0]', 'result_member_seq'),
    ('output', '[BAR_ADDR_W-1:0]', 'result_bar_slot'),
    ('output', '', 'result_bar_phase'),
    ('output', '[31:0]', 'result_member_bytes'),
    ('output', '[1:0]', 'result_status'),
)
PUBLIC = tuple((d, w, 'p120_' + name) for d, w, name in RESULT) + (
    ('output', '', 'p120_parked'),
    ('output', '', 'p120_owner_fault'),
    ('output', '', 'p120_ticket_fire'),
    ('output', '', 'p120_probe_fire'),
    ('output', '', 'p120_state_fire'),
    ('output', '', 'p120_ack_fire'),
)
RAW = (
    'rsp_raw_tag', 'rsp_raw_publish_status', 'rsp_raw_publish_committed_bytes',
    'rsp_raw_fetch_valid', 'rsp_raw_fetch_status', 'rsp_raw_fetch_meta_beats',
    'rsp_raw_child_valid', 'rsp_raw_agg_cta_mask', 'rsp_raw_agg_notified_mask',
    'rsp_raw_agg_outcome', 'rsp_raw_agg_status', 'rsp_raw_agg_codec_status',
    'rsp_raw_lease_protocol_fault',
)
def dims(width, is_pair=False):
    value = ('[1:0]' if is_pair else '') + width
    return value + ' ' if value else ''

def declare(ports, paired):
    return ''.join(f'    {direction} wire {dims(width, paired)}{name},\n'
                   for direction, width, name in ports)

def connect(ports, indent=8, index=''):
    return ''.join(' ' * indent + f'.{name}({name}{index}),\n' for _, _, name in ports)

def parameters(role='ROLE_ID', slot='RESERVED_BAR_SLOT', indent=8):
    return ' ' * indent + f'.ROLE_ID({role}), .RESERVED_BAR_SLOT({slot}),\n'

def project(name, raw):
    if sha256(raw).hexdigest() != PINS[name]:
        raise ValueError(f'{name}: exact input hash drift')
    source = raw.decode('utf-8')
    edits = []
    def put(old, new):
        nonlocal source
        if old == new or source.count(old) != 1:
            raise ValueError(f'{name}: nonunique anchor {old!r}')
        source = source.replace(old, new, 1)
        edits.append((old, new))
    stem = f'module {name} import'
    put(stem, f'module {BOARD_OUT if name == BOARD else name + SUFFIX} import')
    clk = '    input wire              clk,\n' if name in (SCHED, CORE) else '    input wire clk,\n'
    if name in (SCHED, CORE, ISLAND):
        put(clk, declare(LOWER, False) + clk)
        start = '    parameter `STRING INSTANCE_ID = ""'
        put(start, '    parameter logic [1:0] ROLE_ID = 0,\n'
                   "    parameter logic [BAR_ADDR_W-1:0] RESERVED_BAR_SLOT = '0,\n" + start)
        child, new_child, instance = {
            SCHED: ('VX_warp_shared_unit', 'VX_warp_shared_unit_reserved_discard', 'warp_shared_unit'),
            CORE: (SCHED, SCHED + SUFFIX, 'scheduler'),
            ISLAND: (CORE, CORE + SUFFIX, 'u_core'),
        }[name]
        put(f'    {child} #(\n', f'    {new_child} #(\n' + parameters())
        conn_anchor = f'    ) {instance} (\n'
        put(conn_anchor, conn_anchor + connect(LOWER))
    elif name == TILE:
        put(clk, declare(LOWER, True).replace('    input wire [1:0] discard_scope_live,\n',
            '    input wire [1:0] discard_scope_live,\n    output wire [1:0] p120_lower_control_ok,\n') + clk)
        child = f'        {ISLAND} #(\n'
        put(child, f'        {ISLAND}{SUFFIX} #(\n' + parameters("2'(2*r)", 'BAR_SLOT[r]', 12))
        conn_anchor = '        ) u_island (\n'
        put(conn_anchor, conn_anchor + connect(LOWER, 12, '[r]'))
        anchor = '        assign owner_drain_fire[r] = owner_drain_valid[r] && owner_drain_ready[r];\n'
        put(anchor, anchor + """        assign p120_lower_control_ok[r] = lease_active && identity_exact && sealed_q[r]
            && !tile_protocol_fault && !hard_fault_now && !control_offer[r]
            && !transport_late[r] && !control_late[r] && !drain_protocol_fault[r]
            && !control_protocol_fault[r] && !island_protocol_fault[r]
            && !aperture_protocol_fault[r] && !mailbox_protocol_fault[r];
""")
    elif name == TOP:
        put(clk, declare(PUBLIC, True) + '    output wire p120_provenance_fault,\n' + clk)
        anchor = f'    {TILE} #(\n'
        put(anchor, mount() + f'    {TILE}{SUFFIX} #(\n')
        conn_anchor = '    ) u_tile (\n'
        # In top the two passive lower event signals are already the public taps.
        put(conn_anchor, conn_anchor + '        .p120_lower_control_ok,\n' +
            connect(LOWER[:-2]) +
            '        .discard_probe_fire(p120_probe_fire),\n'
            '        .discard_state_fire(p120_state_fire),\n')
    elif name == BOARD:
        extra = (
            ('output', '', 'p120_actual_write'),
            ('output', '', 'p120_actual_zero'),
            ('output', '', 'p120_actual_phase_write'),
            ('output', '', 'p120_actual_phase'),
            ('output', '', 'p120_actual_valid'),
            ('output', '', 'p120_actual_phase_next'),
            ('output', '[BAR_ADDR_W-1:0]', 'p120_actual_write_slot'),
            ('output', '[15:0]', 'p120_actual_events'),
            ('output', '', 'p120_actual_waiters_empty'),
        )
        put(clk, declare(PUBLIC + extra, True) + '    output wire p120_provenance_fault,\n' + clk)
        put(f'\n{TOP} #(\n', f'\n{TOP}{SUFFIX} #(\n')
        put('native-p112-rs-audited-resident-buffered-stock',
            'native-p120-rs-stock-failure-discard')
        conn_anchor = '    ) u_dut (\n'
        put(conn_anchor, conn_anchor + connect(PUBLIC) + '        .p120_provenance_fault,\n')
        bar = 'u_dut.u_tile.g_lane[ROLE].u_island.u_core.scheduler.warp_shared_unit.bar_unit.'
        anchor = '    assign stock_store_valid[ROLE] = ' + bar + 'store_state_write;\n'
        put(anchor, anchor.replace('store_state_write;', 'store_state_write && !p120_state_fire[ROLE];') +
            ''.join(f'    assign {pin}[ROLE] = {expression};\n' for pin, expression in (
                ('p120_actual_write', bar + 'store_state_write'),
                ('p120_actual_zero', bar + 'store_state_wdata == 0'),
                ('p120_actual_phase_write', bar + 'store_phase_write'),
                ('p120_actual_phase', bar + 'phase_r'),
                ('p120_actual_valid', bar + 'store_state_valid'),
                ('p120_actual_phase_next', bar + 'phase_n'),
                ('p120_actual_write_slot', bar + 'store_waddr'),
                ('p120_actual_events', "16'(" + bar + 'events_r)'),
                ('p120_actual_waiters_empty', bar + 'mask_r == 0'),
            )))
    inverse = source
    for old, new in reversed(edits):
        if inverse.count(new) != 1:
            raise ValueError(f'{name}: projection is not uniquely reversible')
        inverse = inverse.replace(new, old, 1)
    if inverse.encode('utf-8') != raw:
        raise ValueError(f'{name}: original bytes were not restored')
    return source.encode('utf-8'), len(edits)

def mount():
    wires = ''.join(f'    wire {dims(w, True)}{n};\n' for _, w, n in LOWER[:-2])
    raw_pins = ''.join(f'        .{n},\n' for n in RAW)
    owner_io = connect(LOWER[1:-2], 12, '[r]')
    public_pins = ''.join(f'            .{n}(p120_{n}[r]),\n' for _, _, n in RESULT)
    return wires + """    wire [1:0] p120_lower_control_ok, ticket_valid, ticket_ready, config_ok, owner_busy;
    wire [31:0] ticket_epoch;
    wire [1:0][31:0] ticket_seq, ticket_bytes;
    wire [1:0] ticket_phase, provenance_scope_live;
    `UNUSED_VAR (owner_busy)
    assign p120_ticket_fire = ticket_valid & ticket_ready;
    assign p120_ack_fire = discard_ack_valid & discard_ack_ready;

    VX_dxa_stock_failure_provenance u_failure_provenance (
        .clk, .reset, .bind_fire(tile_bind_valid && tile_bind_ready), .bind_epoch(tile_bind_epoch),
        .bind_seq(stock_job.bind_seq), .bind_phase(stock_job.bind_phase),
        .retire_fire(group_retire_fire), .lease_live(lease_active), .lease_epoch,
        .lease_seq(lease_member_seq), .seal_fire(owner_drain_fire),
        .seal_epoch(owner_drain_epoch), .seal_seq(owner_drain_seq), .lower_control_ok(p120_lower_control_ok),
        .rsp_fire(rsp_valid && rsp_ready), .rsp_epoch, .rsp_success,
        .rsp_member_projected, .rsp_member_seq, .rsp_member_kind, .rsp_member_status, .rsp_member_bytes,
""" + raw_pins + """        .rsp_raw_agg_bytes({32'(rsp_raw_agg_bytes[2]), 32'(rsp_raw_agg_bytes[1]),
                            32'(rsp_raw_agg_bytes[0])}),
        .ticket_valid, .ticket_ready, .ticket_epoch, .ticket_seq, .ticket_phase, .ticket_bytes,
        .scope_live(provenance_scope_live), .fault(p120_provenance_fault)
    );
    for (genvar r = 0; r < 2; ++r) begin : g_discard_owner
        localparam logic [1:0] PHYSICAL_ROLE = 2'(2*r);
        assign discard_scope_live[r] = provenance_scope_live[r] && config_ok[r];
        VX_dxa_barrier_failure_discard_owner #(
            .ROLE_ID(PHYSICAL_ROLE), .BAR_ADDR_WIDTH(BAR_ADDR_W), .RESERVED_BAR_SLOT(BAR_SLOT[r])
        ) u_owner (
            .clk, .reset, .configuration_ok(config_ok[r]), .busy(owner_busy[r]),
            .parked(p120_parked[r]), .protocol_fault(p120_owner_fault[r]),
            .failure_valid(ticket_valid[r]), .failure_ready(ticket_ready[r]),
            .failure_group_epoch(ticket_epoch), .failure_role(PHYSICAL_ROLE),
            .failure_member_seq(ticket_seq[r]), .failure_bar_slot(BAR_SLOT[r]),
            .failure_bar_phase(ticket_phase[r]),
            // The provenance join can mint only this canonical envelope.
            .failure_group_succeeded(1'b0), .failure_member_projected(1'b1),
            .failure_member_kind(3'd3), .failure_member_status(8'h03),
            .failure_member_bytes(ticket_bytes[r]), .failure_seal_valid(1'b1),
            .failure_seal_group_epoch(ticket_epoch), .failure_seal_role(PHYSICAL_ROLE),
            .failure_seal_member_seq(ticket_seq[r]),
""" + owner_io + public_pins.rstrip().removesuffix(',') + """
        );
    end

"""
def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    for flag in ('scheduler', 'core', 'island', 'tile', 'stock', 'board'):
        parser.add_argument('--' + flag, required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--out', type=Path)
    mode.add_argument('--check', type=Path)
    args = parser.parse_args()
    artifacts, manifest = {}, {}
    for name, path in zip(PINS, (args.scheduler, args.core, args.island, args.tile, args.stock, args.board), strict=True):
        artifact, edits = project(name, path.read_bytes())
        output = (BOARD_OUT if name == BOARD else name + SUFFIX) + '.sv'
        artifacts[output] = artifact
        manifest[output] = dict(input=PINS[name], sha256=sha256(artifact).hexdigest(), edits=edits, inverse=True)
    if args.out:
        args.out.mkdir()
        for name, artifact in artifacts.items():
            with (args.out / name).open('xb') as stream:
                stream.write(artifact)
    else:
        for name, artifact in artifacts.items():
            if (args.check / name).read_bytes() != artifact:
                raise ValueError(f'{name}: retained output drift')
    print(json.dumps(manifest, sort_keys=True))

if __name__ == '__main__':
    main()

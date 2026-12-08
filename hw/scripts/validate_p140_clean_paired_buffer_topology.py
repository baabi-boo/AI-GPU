#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Validate retained, generic Yosys/Slang topology for P140's opt-in P2 root.

The evidence is a completed write_json, not stat text or a mapped netlist.
This checks structure and local retained SRAM geometry, not RTL equivalence,
timing, technology mapping, or physical memory implementation.
"""

import argparse
from collections import Counter
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import stat
import sys


TOP = "VX_p2_clean_paired_buffer_guarded_rs_soc_top"
SCHEMA_VERSION = 1
CORE_LANES, PHY_LANES = 2, 4
REQ_BITS, RSP_BITS = 659, 592
DIR_WAYS, DIR_SETS, DIR_WORD_BITS = 4, 8, 72
P2_REQ_BITS, P2_RSP_BITS = 638, 571
DATA_BANKS, DATA_ROWS, DATA_WORD_BITS, DATA_WREN_BITS = 2, 16, 576, 8

# Public directions and width of one physical lane. Valid/ready are also
# material: a wide ciphertext bus with missing handshakes is not four lanes.
PHY_FIELDS = {
    "phy_cmd_valid": ("output", 1), "phy_cmd_ready": ("input", 1),
    "phy_cmd_op": ("output", 3), "phy_cmd_bank": ("output", 3),
    "phy_cmd_row": ("output", 15), "phy_cmd_col": ("output", 6),
    "phy_cmd_token": ("output", 8), "phy_cmd_wcode": ("output", 576),
    "phy_cpl_valid": ("input", 1), "phy_cpl_ready": ("output", 1),
    "phy_cpl_write": ("input", 1), "phy_cpl_token": ("input", 8),
    "phy_cpl_rcode": ("input", 576), "phy_cpl_error": ("input", 1),
}
CORE_FIELDS = {
    "core_req": ("input", REQ_BITS), "core_req_ready": ("output", 1),
    "core_rsp": ("output", RSP_BITS), "core_rsp_ready": ("input", 1),
    "core_busy": ("output", 1), "core_protocol_fault": ("output", 1),
}
ROOT_PORTS = {
    **{k: (direction, w * PHY_LANES) for k, (direction, w) in PHY_FIELDS.items()},
    **{k: (direction, w * CORE_LANES) for k, (direction, w) in CORE_FIELDS.items()},
    **{key: ("input", w) for key, w in (
        ("clk", 1), ("reset", 1), ("qos_cfg", 37), ("media_format_valid", 1), ("media_format", 2),
    )},
    **{key: ("output", w) for key, w in (
        ("media_format_ready", 1), ("storage_format", 2), ("media_open", 1), ("media_format_fault", 1),
        ("configuration_ok", 1), ("backing_windows_ok", 1), ("slice_busy", 2), ("slice_parked", 2),
        ("coherent_protocol_fault", 2), ("lane_protocol_fault", 2), ("owner_protocol_fault", 2),
        ("backing_protocol_fault", 2), ("rsp_storage_paid", 2), ("rsp_storage_status", 8),
        ("rsp_dir_paid", 2), ("rsp_dir_status", 8), ("directory_init_done", 2),
        ("refresh_overdue", 4), ("phy_protocol_fault", 4), ("guard_protocol_fault", 1),
        ("lane_guard_protocol_fault", 4), ("router_protocol_fault", 6), ("span_protocol_fault", 1),
        ("patrol_protocol_fault", 4), ("mesh_deadlock", 1), ("mesh_ecc_ue", 1),
        ("mesh_perf", 320), ("accepted_local_hits", 32), ("forwarded_remote", 32), ("unsupported_traffic", 1),
    )},
}

# Closed generic RTLIL primitives used by this kind of post-proc,
# post-collect flow. No generic "$..." fallback, technology cells, uncollected
# memory port cells, formal placeholder cells, or latch primitives.
GENERIC = frozenset("""
$abs $add $adff $adffe $alu $and $bmux $buf $bwmux $concat $demux $dff $dffe $dffsr $dffsre
$div $divfloor $eq $eqx $fa $ff $ge $gt $le $logic_and $logic_not $logic_or $lt $lut $macc
$macc_v2 $mem_v2 $mod $modfloor $mul $mux $ne $neg $nex $not $or $pmux $pow
$reduce_and $reduce_bool $reduce_or $reduce_xnor $reduce_xor $sdff $sdffce $sdffe
$shift $shiftx $shl $shr $slice $sop $sshl $sshr $sub $xnor $xor
""".split())
BOX_FLAGS = ("blackbox", "whitebox", "lib_whitebox")
LATCH_TYPES = frozenset(("$adlatch", "$dlatch", "$dlatchsr", "$sr"))
PARAMOD_HASH = re.compile(r"\$paramod\$[0-9a-fA-F]{40}\\([A-Za-z_][A-Za-z0-9_]*)")
PARAMOD_VALUES = re.compile(r"\$paramod\\([A-Za-z_][A-Za-z0-9_]*)\\.+")
SLANG_ROLE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\$" + re.escape(TOP) + r"\..+")
CONSTANTS = frozenset(("0", "1", "x", "z"))
CHUNK = 256 << 10
MAX_RECORD_CHARS = 16 << 20
MAX_OBJECT_MEMBERS = 2 << 20
MAX_INSTANCES = 20000
SPACE = re.compile(r"[ \t\r\n]*")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def bare(name):
    return name[1:] if name.startswith("\\") else name


def module_role(name):
    """Classify a definition's spelling; never change the instance edge."""
    name = bare(name)
    for pattern in (SLANG_ROLE, PARAMOD_HASH, PARAMOD_VALUES):
        match = pattern.fullmatch(name)
        if match is not None:
            return match[1]
    return name


def duplicate_free(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, f"duplicate JSON key {key!r}")
        obj[key] = value
    return obj


def invalid_constant(token):
    raise ValueError(f"non-JSON numeric value {token!r}")


class Stream:
    """Small-buffer JSON reader; discard cell/net records after inspecting them."""

    def __init__(self, stream):
        self.stream = stream
        self.buffer = ""
        self.at = 0
        self.consumed = 0
        self.eof = False
        self.decoder = json.JSONDecoder(object_pairs_hook=duplicate_free, parse_constant=invalid_constant)

    def refill(self):
        if self.eof:
            return False
        self.consumed += self.at
        self.buffer = self.buffer[self.at:]
        self.at = 0
        more = self.stream.read(CHUNK)
        if not more:
            self.eof = True
            return False
        self.buffer += more
        return True

    def peek(self):
        while True:
            self.at = SPACE.match(self.buffer, self.at).end()
            if self.at < len(self.buffer):
                return self.buffer[self.at]
            if not self.refill():
                return ""

    def take(self, ch):
        require(self.peek() == ch, f"expected {ch!r} at JSON character {self.consumed + self.at}")
        self.at += 1

    def value(self):
        require(self.peek(), "unexpected end of retained JSON")
        while True:
            try:
                value, end = self.decoder.raw_decode(self.buffer, self.at)
                require(end - self.at <= MAX_RECORD_CHARS, "oversized retained JSON record")
                self.at = end
                return value
            except json.JSONDecodeError as exc:
                require(len(self.buffer) - self.at < MAX_RECORD_CHARS and self.refill(),
                        f"invalid or oversized JSON record near character {self.consumed + self.at}: {exc.msg}")

    def members(self):
        self.take("{")
        if self.peek() == "}":
            self.take("}")
            return
        seen = set()
        while True:
            require(self.peek() == '"', f"expected JSON member near character {self.consumed + self.at}")
            key = self.value()
            require(key not in seen and len(seen) < MAX_OBJECT_MEMBERS, f"duplicate/oversized JSON member {key!r}")
            seen.add(key)
            self.take(":")
            yield key
            if self.peek() == "}":
                self.take("}")
                return
            self.take(",")


def object_value(value, context):
    require(isinstance(value, dict), f"{context}: expected JSON object")
    return value


def uint(value, context):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value and len(value) <= 128 and set(value) <= {"0", "1"}:
        return int(value, 2)
    raise ValueError(f"{context}: expected a known unsigned RTLIL integer")


def bits(value, context):
    require(isinstance(value, list)
            and all((type(bit) is int and bit >= 2) or (isinstance(bit, str) and bit in CONSTANTS)
                    for bit in value), f"{context}: invalid RTLIL wire/constant vector")
    return tuple(value)


def box_flags(attrs, context):
    return tuple(key for key in BOX_FLAGS if key in attrs and uint(attrs[key], f"{context}.{key}") != 0)


@dataclass(frozen=True, slots=True)
class Port:
    direction: str
    bits: tuple


@dataclass(frozen=True, slots=True)
class Cell:
    name: str
    raw_type: str
    connections: dict


@dataclass(frozen=True, slots=True)
class Geometry:
    cell: str
    memory_id: str
    width: int
    depth: int
    address_bits: int
    offset: int
    read_ports: int
    write_ports: int
    read_data: tuple = field(repr=False)
    read_addr: tuple = field(repr=False)


@dataclass(slots=True)
class Module:
    ports: dict = field(default_factory=dict)
    attributes: dict = field(default_factory=dict)
    instances: dict = field(default_factory=dict)
    primitive_counts: Counter = field(default_factory=Counter)
    memories: list = field(default_factory=list)
    ram_enable_registers: list = field(default_factory=list)
    uncollected: list = field(default_factory=list)
    boxed_cells: list = field(default_factory=list)


def memory_geometry(name, cell, context):
    params = object_value(cell.get("parameters"), f"{context}.parameters")
    memid = params.get("MEMID")
    require(isinstance(memid, str) and memid, f"{context}: missing actual collected MEMID")
    w, d, ab, offset, rd, wr = (uint(params.get(k), f"{context}.{k}") for k in
                                ("WIDTH", "SIZE", "ABITS", "OFFSET", "RD_PORTS", "WR_PORTS"))
    require(w and d and ab >= (offset + d - 1).bit_length() and rd + wr > 0,
            f"{context}: impossible collected memory geometry")
    conn = object_value(cell.get("connections"), f"{context}.connections")
    vectors = {}
    for key, width in {
        "RD_ADDR": rd * ab, "RD_DATA": rd * w, "RD_EN": rd, "RD_CLK": rd,
        "WR_ADDR": wr * ab, "WR_DATA": wr * w, "WR_EN": wr * w, "WR_CLK": wr,
    }.items():
        vectors[key] = bits(conn.get(key), f"{context}.{key}")
        require(len(vectors[key]) == width, f"{context}.{key}: collected memory width is not {width}")
    return Geometry(name, bare(memid), w, d, ab, offset, rd, wr, vectors["RD_DATA"], vectors["RD_ADDR"])


def parse_module(reader, name):
    mod = Module()
    observed = set()
    ram_leaf = module_role(name) in ("VX_dp_ram", "VX_sp_ram")
    for key in reader.members():
        observed.add(key)
        if key == "attributes":
            mod.attributes = object_value(reader.value(), f"{name}.attributes")
        elif key == "ports":
            for port in reader.members():
                val = object_value(reader.value(), f"{name}.{port}")
                direction = val.get("direction")
                require(direction in ("input", "output", "inout"), f"{name}.{port}: invalid port direction")
                mod.ports[port] = Port(direction, bits(val.get("bits"), f"{name}.{port}"))
        elif key == "cells":
            for label in reader.members():
                cell = object_value(reader.value(), f"{name}.{label}")
                context = f"{name}.{label}"
                ty = cell.get("type")
                require(isinstance(ty, str) and ty, f"{context}: empty cell type")
                flags = box_flags(object_value(cell.get("attributes", {}), f"{context}.attributes"), context)
                if flags:
                    mod.boxed_cells.append((label, flags))
                if ty in GENERIC:
                    mod.primitive_counts[ty] += 1
                    if ty == "$mem_v2":
                        mod.memories.append(memory_geometry(label, cell, context))
                    elif ram_leaf and ty == "$dffe":
                        conn = object_value(cell.get("connections"), f"{context}.connections")
                        mod.ram_enable_registers.append(tuple(bits(conn.get(pin), f"{context}.{pin}")
                                                               for pin in ("D", "Q", "CLK", "EN")))
                else:
                    conn = object_value(cell.get("connections"), f"{context}.connections")
                    mod.instances[label] = Cell(label, ty, {p: bits(v, f"{context}.{p}") for p, v in conn.items()})
        elif key in ("netnames", "memories", "processes", "parameter_default_values"):
            for item in reader.members():
                reader.value()
                if key in ("memories", "processes"):
                    mod.uncollected.append((key, item))
        else:
            reader.value()
    require({"attributes", "ports", "cells"} <= observed, f"{name}: incomplete module object")
    return mod


def read_design(netlist):
    require(stat.S_ISREG(netlist.lstat().st_mode), "retained JSON must be a regular non-symlink file")
    with netlist.open("r", encoding="utf-8") as stream:
        before = os.fstat(stream.fileno())
        reader = Stream(stream)
        modules, creator = {}, None
        for key in reader.members():
            if key == "creator":
                creator = reader.value()
            elif key == "modules":
                for name in reader.members():
                    modules[name] = parse_module(reader, name)
            else:
                # write_json can include models in other flows; they do not
                # authorize undeclared reachable modules in this profile.
                reader.value()
        require(not reader.peek(), "trailing data after retained JSON")
        after = os.fstat(stream.fileno())
        stamp = lambda st: (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        require(stamp(before) == stamp(after) == stamp(netlist.lstat()), "retained JSON changed during validation")
    require(isinstance(creator, str) and creator.startswith("Yosys ") and modules,
            "not a nonempty Yosys retained JSON")
    return creator, modules


class Hierarchy:
    def __init__(self, modules):
        self.modules = modules
        roots = [name for name, mod in modules.items()
                 if "top" in mod.attributes and uint(mod.attributes["top"], f"{name}.top")]
        require(len(roots) == 1 and bare(roots[0]) == TOP, f"unexpected retained root definition(s): {roots}")
        self.root = roots[0]
        self.visited = {}
        self.roles = Counter()
        self.primitives = Counter()
        self._collect()

    def _collect(self):
        work = [((), self.root, ())]
        while work:
            path, name, previous = work.pop()
            where = "/".join((TOP, *path))
            require(name not in previous, f"{where}: recursive hierarchy")
            require(len(self.visited) < MAX_INSTANCES, "retained hierarchy instance limit exceeded")
            mod = self.modules[name]
            flags = box_flags(mod.attributes, where)
            require(not flags, f"{where}: reachable blackbox/whitebox {flags}")
            require(not mod.boxed_cells, f"{where}: reachable blackbox/whitebox cell: {mod.boxed_cells[:1]}")
            require(not mod.uncollected, f"{where}: uncollected memory/process: {mod.uncollected[:1]}")
            self.visited[path] = name
            self.roles[module_role(name)] += 1
            self.primitives.update(mod.primitive_counts)
            for label, cell in sorted(mod.instances.items(), reverse=True):
                location = f"{where}/{label}"
                ty = bare(cell.raw_type)
                require(ty not in LATCH_TYPES and not (ty.startswith("$_") and "LATCH" in ty.upper()),
                        f"{location}: reachable latch {cell.raw_type!r}")
                require(cell.raw_type in self.modules, f"{location}: unresolved cell type {cell.raw_type!r}")
                child = self.modules[cell.raw_type]
                for signal, vector in cell.connections.items():
                    port = child.ports.get(signal)
                    # An explicitly empty output is the normal spelling of
                    # an unused pin. Required alias checks below do not accept it.
                    require(port is not None and (len(vector) == len(port.bits) or
                                                      (not vector and port.direction == "output")),
                            f"{location}.{signal}: connection does not match child port shape")
                work.append(((*path, label), cell.raw_type, (*previous, name)))

    def body(self, path):
        return self.modules[self.visited[path]]

    def instance(self, parent, label, role):
        path = (*parent, label)
        name = self.visited.get(path)
        require(name is not None and module_role(name) == role,
                f"{'/'.join((TOP, *path))}: expected reachable {role}, found {name!r}")
        return path, self.body(parent).instances[label]

    def expected_count(self, role, count):
        require(self.roles[role] == count, f"{role}: expected {count} reachable instance(s), found {self.roles[role]}")


def port_shapes(module):
    return {name: (port.direction, len(port.bits)) for name, port in module.ports.items()}


def check_ports(module, expected, role, *, exact=False):
    actual = port_shapes(module)
    bad = {k: (want, actual.get(k)) for k, want in expected.items() if actual.get(k) != want}
    extra = sorted(actual.keys() - expected.keys()) if exact else []
    require(not bad and not extra, f"{role}: port ABI mismatch: changed={bad}, extra={extra}")


def connection(cell, pin):
    value = cell.connections.get(pin)
    require(value, f"{cell.name}.{pin}: missing retained connection")
    return value


def bridge_ports(module, child, names, context):
    for name in names:
        require(name in module.ports and connection(child, name) == module.ports[name].bits,
                f"{context}.{name}: physical boundary vector changed")


def wire_pair(source, out_pin, target, in_pin):
    require(connection(source, out_pin) == connection(target, in_pin),
            f"{source.name}.{out_pin} does not match {target.name}.{in_pin}")


def lane_pair(parent, bus, child, port, index, width):
    group = parent.ports.get(bus)
    require(group is not None and len(group.bits) == CORE_LANES * width
            and connection(child, port) == group.bits[index * width:(index + 1) * width],
            f"{child.name}.{port}: wrong home index or packed lane slice of {bus}")


def local_ram(hierarchy, path, expected_width, expected_depth, expected_wr, *, dual):
    module = hierarchy.body(path)
    width, depth = expected_width, expected_depth
    abits = (depth - 1).bit_length()
    shape = {
        "clk": ("input", 1), "reset": ("input", 1), "read": ("input", 1), "write": ("input", 1),
        "wren": ("input", 1 if dual else DATA_WREN_BITS), "wdata": ("input", width), "rdata": ("output", width),
    }
    if dual:
        shape.update(raddr=("input", abits), waddr=("input", abits))
    else:
        shape["addr"] = ("input", abits)
    where = "/".join(path)
    check_ports(module, shape, where, exact=True)
    require(len(module.memories) == module.primitive_counts["$mem_v2"] == 1 and not module.instances,
            f"{where}: not one locally retained memory cell")
    mem = module.memories[0]
    require((mem.width, mem.depth, mem.offset, mem.read_ports, mem.write_ports) ==
            (width, depth, 0, 1, expected_wr),
            f"{where}: unexpected real collected RAM geometry {mem}")
    pin = lambda name: module.ports[name].bits
    controls = (pin("clk"), pin("read"))
    if dual:
        # Read-first directory: its actual output register must capture
        # this memory read, not a disconnected shape-compatible array.
        live = mem.read_addr == pin("raddr") and (mem.read_data, pin("rdata"), *controls) in module.ram_enable_registers
    else:
        # Write-first stock RAM captures the read address and exposes the
        # actual retained array's output, without a proxy data source.
        live = mem.read_data == pin("rdata") and (pin("addr"), mem.read_addr, *controls) in module.ram_enable_registers
    require(live, f"{where}: collected RAM read data/address is not connected through the real enabled stock register")
    return {
        "instance": where, "module": hierarchy.visited[path], "cell": mem.cell, "memory_id": mem.memory_id,
        "width": mem.width, "depth": mem.depth, "offset": mem.offset, "address_bits": mem.address_bits,
        "read_ports": mem.read_ports, "write_ports": mem.write_ports, "enable_bits": shape["wren"][1],
        "memory_bits": mem.width * mem.depth,
    }


def boundaries(h):
    root = h.body(())
    check_ports(root, ROOT_PORTS, TOP, exact=True)
    check_input = [bit for port in root.ports.values() if port.direction == "input" for bit in port.bits]
    require(all(type(bit) is int for bit in check_input) and len(set(check_input)) == len(check_input),
            f"{TOP}: folded/aliased external input identities")
    transport, tc = h.instance((), "u_transport", "VX_p2_clean_paired_buffer_mesh_channel")
    slices, sc = h.instance((), "u_coherent_slices", "VX_p2_clean_paired_release_rs_slices_top")
    admission, _ = h.instance(transport, "u_admission", "VX_p2_clean_paired_buffer_core_guard")
    mesh, _ = h.instance(transport, "u_mesh", "VX_noc_mesh_top")
    route, _ = h.instance(transport, "u_route", "VX_p2_noc_l2_ucie_adapter")
    bridge_ports(root, tc, CORE_FIELDS, "root.transport")
    bridge_ports(root, sc, PHY_FIELDS, "root.slices")
    for signal, pin in (("slice_req", "req_in"), ("slice_req_ready", "req_ready"),
                        ("slice_rsp", "rsp_out"), ("slice_rsp_ready", "rsp_out_ready")):
        wire_pair(tc, signal, sc, pin)

    storage, sto = h.instance(slices, "u_storage", "VX_p2_clean_paired_rs_storage_backend")
    owner, own = h.instance(storage, "u_response_owner", "VX_hbm3e_p2_paired_sector_response_owner")
    backing, back = h.instance(storage, "u_backing", "VX_hbm3e_banked_guarded_rs_p2_backing_top")
    span, sp = h.instance(backing, "u_span", "VX_hbm3e_banked_guarded_rs_span_service")
    patrol, pat = h.instance(span, "u_patrol_service", "VX_hbm3e_banked_guarded_rs_patrol_service")
    banked, bank = h.instance(patrol, "u_banked", "VX_hbm3e_banked_guarded_rs_codeword_top")
    for parent, child in ((slices, sto), (storage, back), (backing, sp), (span, pat), (patrol, bank)):
        bridge_ports(h.body(parent), child, PHY_FIELDS, "/".join(parent))
    for src, dst in (("mem_req_out", "mem_req_in"), ("mem_req_ready", "mem_req_ready"),
                     ("mem_rsp_in", "mem_rsp_out"), ("mem_rsp_ready", "mem_rsp_ready")):
        wire_pair(own, src, back, dst)
    return root, slices, storage, owner, own, backing, banked, (transport, admission, mesh, route, span, patrol)


def assert_packed_phy(h, banked):
    channels = []
    module = h.body(banked)
    for index in range(PHY_LANES):
        path, cell = h.instance(banked, f"g_lane[{index}].u_channel", "VX_hbm3e_codeword_channel")
        h.instance(banked, f"g_lane[{index}].u_guard", "VX_hbm3e_beat_guard")
        channels.append((path, cell))
    order = {}
    for name, (direction, width) in PHY_FIELDS.items():
        want = (direction, PHY_LANES * width)
        port = module.ports.get(name)
        require(port is not None and (port.direction, len(port.bits)) == want, f"{name}: wrong real backed PHY array")
        chunks = [port.bits[i * width:(i + 1) * width] for i in range(PHY_LANES)]
        actual = [connection(cell, name) for _, cell in channels]
        # This observed Slang ABI keeps packed [3:0] controls
        # lane0 at the low bits; unpacked [4] vectors put it high.
        expected = chunks if width == 1 else chunks[::-1]
        require(actual == expected,
                f"{name}: physical channels do not consume the four ordered width-{width} lane vectors")
        order[name] = "lane0_low_bits" if width == 1 else "lane0_high_bits"
    return order, ["/".join(path) for path, _ in channels]


def check_homes(h, slices, storage, owner, own, backing):
    homes, lane_cells = [], []
    for index in range(CORE_LANES):
        path, co = h.instance(slices, f"g_slice[{index}].u_slice", "VX_l2_clean_paired_release_slice")
        queue, _ = h.instance(path, "u_coh_order_q", "VX_l2_coh_order_q")
        coordinator, _ = h.instance(path, "u_coordinator", "VX_l2_clean_paired_release_coordinator")
        directory, _ = h.instance(path, "u_directory", "VX_l2_clean_paired_release_dir")
        h.instance(directory, "u_write_encoder", "VX_l2_ecc_enc")
        for pin, w in (("req_in", REQ_BITS), ("req_ready", 1), ("rsp_out", RSP_BITS), ("rsp_out_ready", 1)):
            lane_pair(h.body(slices), pin, co, pin, index, w)
        lane, lane_cell = h.instance(storage, f"g_slice[{index}].u_lane", "VX_l2_clean_paired_typed_storage_lane")
        lane_cells.append(lane_cell)
        endpoint, _ = h.instance(lane, "u_endpoint", "VX_l2_paired_sector_backing_endpoint")
        resident, _ = h.instance(endpoint, "u_residency", "VX_l2_sector_residency")
        data, _ = h.instance(resident, "u_data_bank", "VX_l2_data_bank")
        backing_port, _ = h.instance(backing, f"g_slice[{index}].u_port", "VX_hbm3e_rs_slice_backing_port_addr26")
        dir_mem, data_mem = [], []
        for way in range(DIR_WAYS):
            ram, actual_ram = h.instance(directory, f"g_way[{way}].u_dir_way_ram", "VX_dp_ram")
            _, decoder = h.instance(directory, f"g_way[{way}].u_way_decoder", "VX_l2_ecc_dec")
            wire_pair(actual_ram, "rdata", decoder, "codeword_in")
            dir_mem.append(local_ram(h, ram, DIR_WORD_BITS, DIR_SETS, 1, dual=True))
        for bank in range(DATA_BANKS):
            ram, _ = h.instance(data, f"g_banks[{bank}].u_bank_sram", "VX_sp_ram")
            data_mem.append(local_ram(h, ram, DATA_WORD_BITS, DATA_ROWS, DATA_WREN_BITS, dual=False))
        for cell, marker, expected_count in ((h.body(directory), r"g_way\[[0-9]+\]\.u_dir_way_ram", DIR_WAYS),
                                             (h.body(data), r"g_banks\[[0-9]+\]\.u_bank_sram", DATA_BANKS)):
            require(sum(bool(re.fullmatch(marker, name)) for name in cell.instances) == expected_count,
                    f"home {index}: unexpected extra retained RAM instance in scoped wrapper")
        homes.append({
            "home": index, "coherence_slice": "/".join(path), "order_queue": "/".join(queue),
            "coordinator": "/".join(coordinator), "directory": "/".join(directory),
            "typed_storage_lane": "/".join(lane), "endpoint": "/".join(endpoint), "residency": "/".join(resident),
            "stock_data_bank": "/".join(data), "backing_port": "/".join(backing_port),
            "directory_ram": dir_mem, "stock_data_ram": data_mem,
        })

    lanes_to_owner = {
        "p2_req_in": ("p2_req_out", "input", P2_REQ_BITS),
        "p2_req_ready": ("p2_req_ready", "output", 1),
        "p2_read_rsp_out": ("p2_read_rsp_in", "output", P2_RSP_BITS),
        "p2_read_rsp_ready": ("p2_read_rsp_ready", "input", 1),
        "slice_busy": ("p2_owner_busy", "output", 1),
        **{key: (key, direction, width) for key, direction, width in (
            ("write_receipt_valid", "output", 1), ("write_receipt_ready", "input", 1),
            ("write_receipt_id", "output", 8), ("write_receipt_addr", "output", 48),
            ("write_receipt_partition", "output", 3), ("write_receipt_strobe", "output", 64),
            ("write_receipt_status", "output", 3),
        )},
    }
    check_ports(h.body(owner), {pin: (direction, CORE_LANES * width)
                               for pin, (_, direction, width) in lanes_to_owner.items()}, "/".join(owner))
    for pin, (lane_pin, _, width) in lanes_to_owner.items():
        words = [connection(cell, lane_pin) for cell in lane_cells]
        require(len(words[0]) == len(words[1]) == width and connection(own, pin) == (*words[0], *words[1]),
                f"{'/'.join(owner)}.{pin}: concrete lane assignment differs from two original slices")
    return homes


def summarize(creator, modules):
    h = Hierarchy(modules)
    root, slices, storage, owner, own, backing, banked, ancestors = boundaries(h)
    order, channels = assert_packed_phy(h, banked)
    homes = check_homes(h, slices, storage, owner, own, backing)
    for role, count in {
        TOP: 1, "VX_p2_clean_paired_buffer_mesh_channel": 1, "VX_noc_mesh_top": 1,
        "VX_p2_clean_paired_buffer_core_guard": 1, "VX_p2_noc_l2_ucie_adapter": 1,
        "VX_p2_clean_paired_release_rs_slices_top": 1, "VX_p2_clean_paired_rs_storage_backend": 1,
        "VX_hbm3e_p2_paired_sector_response_owner": 1, "VX_hbm3e_banked_guarded_rs_p2_backing_top": 1,
        "VX_l2_clean_paired_release_slice": CORE_LANES, "VX_l2_coh_order_q": CORE_LANES,
        "VX_l2_clean_paired_release_coordinator": CORE_LANES, "VX_l2_clean_paired_release_dir": CORE_LANES,
        "VX_l2_clean_paired_typed_storage_lane": CORE_LANES, "VX_l2_paired_sector_backing_endpoint": CORE_LANES,
        "VX_l2_sector_residency": CORE_LANES, "VX_l2_data_bank": CORE_LANES,
        "VX_hbm3e_rs_slice_backing_port_addr26": CORE_LANES,
        "VX_hbm3e_codeword_channel": PHY_LANES, "VX_hbm3e_beat_guard": PHY_LANES,
    }.items():
        h.expected_count(role, count)
    all_memory = Counter()
    for path in h.visited:
        for mem in h.body(path).memories:
            all_memory[mem.width, mem.depth] += 1
    mem_count = sum(all_memory.values())
    require(mem_count == h.primitives["$mem_v2"], "retained recursive memory/primitive count differs")
    directories = [row for home in homes for row in home["directory_ram"]]
    data_banks = [row for home in homes for row in home["stock_data_ram"]]
    require(len(directories) == CORE_LANES * DIR_WAYS and len(data_banks) == CORE_LANES * DATA_BANKS
            and len({row["instance"] for row in directories + data_banks}) == len(directories) + len(data_banks),
            "retained home arrays are not independently reachable instances")
    summary = {
        "schema_version": SCHEMA_VERSION, "scope": "retained_generic_unmapped_structure_only",
        "creator": creator, "root": h.root, "root_port_count": len(root.ports),
        "root_port_bits": sum(len(port.bits) for port in root.ports.values()),
        "root_ports": {key: {"direction": port.direction, "width": len(port.bits)}
                       for key, port in sorted(root.ports.items())},
        "reachable_module_definition_count": len(set(h.visited.values())),
        "reachable_instances_excluding_root": len(h.visited) - 1,
        "reachable_module_roles": dict(sorted(h.roles.items())),
        "reachable_generic_cell_count": sum(h.primitives.values()),
        "reachable_generic_cells": dict(sorted(h.primitives.items())),
        "retained_memory_count": mem_count,
        "retained_memory_bits": sum(w * d * count for (w, d), count in all_memory.items()),
        "retained_memory_geometry": [
            {"width": w, "depth": d, "count": count} for (w, d), count in sorted(all_memory.items())
        ],
        "unresolved_cells": 0, "blackbox_or_whitebox_modules_or_cells": 0, "latch_cells": 0,
        "transport_chain": ["/".join(path) for path in ancestors],
        "backing": "/".join(backing), "response_owner": "/".join(owner),
        "phy_lane_count": len(channels), "phy_channels": channels, "phy_vector_bit_order": order,
        "home_count": len(homes), "homes": homes,
        "directory_ram_count": len(directories), "directory_ram_bits": sum(row["memory_bits"] for row in directories),
        "stock_data_ram_count": len(data_banks), "stock_data_ram_bits": sum(row["memory_bits"] for row in data_banks),
    }
    return summary


def validate_topology(netlist: Path) -> dict:
    """Read one immutable retained JSON and fail closed on a structural mismatch."""
    creator, modules = read_design(Path(netlist))
    return summarize(creator, modules)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("netlist", type=Path, help="completed Yosys write_json with retained module hierarchy")
    args = parser.parse_args()
    try:
        result = validate_topology(args.netlist)
    except (OSError, ValueError, RecursionError) as exc:
        print(f"P140 retained topology: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

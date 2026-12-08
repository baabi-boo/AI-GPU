#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Synthetic parser/topology falsifiers, not Yosys or mounted evidence."""
from copy import deepcopy
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest


def load_sibling():
    path = Path(__file__).resolve().with_name("validate_p140_clean_paired_buffer_topology.py")
    spec = importlib.util.spec_from_file_location("validate_p140_clean_paired_buffer_topology", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load sibling topology validator {path.name}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


p = load_sibling()


def build_fixture():
    modules = {}
    ids = {}
    inout = lambda width: ("input", width)

    def add_module(name, shape):
        start = 2
        ports = {}
        for label, (direction, width) in shape.items():
            ports[label] = {"direction": direction, "bits": list(range(start, start + width))}
            start += width
        modules[name] = {"attributes": {}, "ports": ports, "cells": {}, "netnames": {}}
        ids[name] = start
        return name

    def wires(module, width):
        first = ids[module]
        ids[module] += width
        return list(range(first, first + width))

    def vec(module, key):
        return modules[module]["ports"][key]["bits"]

    def child(module, label, role, shape=None, bind=None, raw=None):
        shape = shape or {}
        bind = bind or {}
        key = raw or role + "$" + p.TOP + "." + label + "." + str(len(modules))
        if key not in modules:
            add_module(key, shape)
        mod = modules[key]
        modules[module]["cells"][label] = {
            "type": key, "attributes": {},
            "connections": {name: bind[name] if name in bind else wires(module, len(port["bits"]))
                            for name, port in mod["ports"].items()},
        }
        return key

    def alias_ports(parent, names):
        return {key: vec(parent, key) for key in names}

    def ram_leaf(parent, label, dual):
        width, depth, abits, wr = (72, 8, 3, 1) if dual else (576, 16, 4, 8)
        role = "VX_dp_ram" if dual else "VX_sp_ram"
        # Both canonical Yosys parameterized spellings are read through
        # exact raw edges, and one definition is reused multiple times.
        raw = r"$paramod\VX_dp_ram\SIZE=8" if dual else r"$paramod$" + "a"*40 + r"\VX_sp_ram"
        shape = {k: inout(w) for k, w in (
            ("clk", 1), ("reset", 1), ("read", 1), ("write", 1), ("wren", wr), ("wdata", width),
        )}
        shape["rdata"] = ("output", width)
        shape.update({"raddr": inout(abits), "waddr": inout(abits)} if dual else {"addr": inout(abits)})
        ram = child(parent, label, role, shape, raw=raw)
        rd_addr = vec(ram, "raddr") if dual else wires(ram, abits)
        rd_data = wires(ram, width) if dual else vec(ram, "rdata")
        d, q = (rd_data, vec(ram, "rdata")) if dual else (vec(ram, "addr"), rd_addr)
        modules[ram]["cells"]["retained_read_register"] = {
            "type": "$dffe", "attributes": {},
            "connections": {"D": d, "Q": q, "CLK": vec(ram, "clk"), "EN": vec(ram, "read")},
        }
        modules[ram]["cells"]["retained_storage"] = {
            "type": "$mem_v2", "attributes": {},
            "parameters": {"MEMID": r"\ram",
                           **{k: f"{v:032b}" for k, v in (
                               ("WIDTH", width), ("SIZE", depth), ("ABITS", abits), ("OFFSET", 0),
                               ("RD_PORTS", 1), ("WR_PORTS", wr),
                           )}},
            "connections": {"RD_ADDR": rd_addr, "RD_DATA": rd_data,
                            **{key: ["0"] * w for key, w in (
                ("RD_EN", 1), ("RD_CLK", 1), ("WR_ADDR", abits * wr),
                ("WR_DATA", width * wr), ("WR_EN", width * wr), ("WR_CLK", wr),
            )}},
        }
        return modules[parent]["cells"][label]["connections"]["rdata"]

    root = add_module(p.TOP, p.ROOT_PORTS)
    modules[root]["attributes"]["top"] = "1"
    phy = {k: (direction, p.PHY_LANES * w) for k, (direction, w) in p.PHY_FIELDS.items()}
    core = {k: (direction, p.CORE_LANES * w) for k, (direction, w) in p.CORE_FIELDS.items()}
    home = {"req_in": inout(p.REQ_BITS), "req_ready": ("output", 1),
            "rsp_out": ("output", p.RSP_BITS), "rsp_out_ready": inout(1)}
    home_vec = {name: (direction, 2 * w) for name, (direction, w) in home.items()}
    remap = {"slice_req": "req_in", "slice_req_ready": "req_ready",
             "slice_rsp": "rsp_out", "slice_rsp_ready": "rsp_out_ready"}
    transport_ports = {**core, **{key: home_vec[mapped] for key, mapped in remap.items()}}
    local_links = {key: wires(root, transport_ports[key][1]) for key in remap}
    transport = child(root, "u_transport", "VX_p2_clean_paired_buffer_mesh_channel", transport_ports,
                      {**alias_ports(root, core), **local_links})
    slices = child(root, "u_coherent_slices", "VX_p2_clean_paired_release_rs_slices_top", {**phy, **home_vec},
                   {**alias_ports(root, phy), **{mapped: local_links[key] for key, mapped in remap.items()}})
    child(transport, "u_admission", "VX_p2_clean_paired_buffer_core_guard")
    child(transport, "u_mesh", "VX_noc_mesh_top")
    child(transport, "u_route", "VX_p2_noc_l2_ucie_adapter")
    storage = child(slices, "u_storage", "VX_p2_clean_paired_rs_storage_backend", phy, alias_ports(slices, phy))
    memory_link = {"mem_req_out": ("mem_req_in", 1276), "mem_req_ready": ("mem_req_ready", 2),
                   "mem_rsp_in": ("mem_rsp_out", 1142), "mem_rsp_ready": ("mem_rsp_ready", 2)}
    buffers = {key: wires(storage, width) for key, (_, width) in memory_link.items()}
    back = child(storage, "u_backing", "VX_hbm3e_banked_guarded_rs_p2_backing_top",
                 {**phy, **{raw: inout(w) for raw, w in memory_link.values()}},
                 {**alias_ports(storage, phy), **{raw: buffers[key] for key, (raw, _) in memory_link.items()}})
    span = child(back, "u_span", "VX_hbm3e_banked_guarded_rs_span_service", phy, alias_ports(back, phy))
    patrol = child(span, "u_patrol_service", "VX_hbm3e_banked_guarded_rs_patrol_service", phy, alias_ports(span, phy))
    banked = child(patrol, "u_banked", "VX_hbm3e_banked_guarded_rs_codeword_top", phy, alias_ports(patrol, phy))
    for lane in range(4):
        bridge = {}
        for key, (_, width) in p.PHY_FIELDS.items():
            index = lane if width == 1 else 3 - lane
            bridge[key] = vec(banked, key)[index * width:(index + 1) * width]
        child(banked, f"g_lane[{lane}].u_channel", "VX_hbm3e_codeword_channel", p.PHY_FIELDS, bridge)
        child(banked, f"g_lane[{lane}].u_guard", "VX_hbm3e_beat_guard")

    ownership = {
        "p2_req_in": ("p2_req_out", 638), "p2_req_ready": ("p2_req_ready", 1),
        "p2_read_rsp_out": ("p2_read_rsp_in", 571), "p2_read_rsp_ready": ("p2_read_rsp_ready", 1),
        "slice_busy": ("p2_owner_busy", 1),
        **{key: (key, width) for key, width in (
            ("write_receipt_valid", 1), ("write_receipt_ready", 1), ("write_receipt_id", 8),
            ("write_receipt_addr", 48), ("write_receipt_partition", 3), ("write_receipt_strobe", 64),
            ("write_receipt_status", 3),
        )},
    }
    owner_bind = {key: buffers.get(key, []) for key in memory_link}
    for key in ownership:
        owner_bind[key] = []
    for index in range(2):
        top = child(slices, f"g_slice[{index}].u_slice", "VX_l2_clean_paired_release_slice", home,
                    {k: vec(slices, k)[index*w:(index+1)*w] for k, (_, w) in home.items()})
        child(top, "u_coh_order_q", "VX_l2_coh_order_q")
        child(top, "u_coordinator", "VX_l2_clean_paired_release_coordinator")
        directory = child(top, "u_directory", "VX_l2_clean_paired_release_dir")
        child(directory, "u_write_encoder", "VX_l2_ecc_enc")
        for way in range(4):
            word = ram_leaf(directory, f"g_way[{way}].u_dir_way_ram", True)
            child(directory, f"g_way[{way}].u_way_decoder", "VX_l2_ecc_dec",
                  {"codeword_in": inout(72)}, {"codeword_in": word})
        lane_bind = {signal: wires(storage, width) for signal, width in ownership.values()}
        for pin, (signal, _) in ownership.items():
            owner_bind[pin].extend(lane_bind[signal])
        lane = child(storage, f"g_slice[{index}].u_lane", "VX_l2_clean_paired_typed_storage_lane",
                     {key: inout(width) for key, width in ownership.values()}, lane_bind)
        ep = child(lane, "u_endpoint", "VX_l2_paired_sector_backing_endpoint")
        res = child(ep, "u_residency", "VX_l2_sector_residency")
        data = child(res, "u_data_bank", "VX_l2_data_bank")
        for bank in range(2):
            ram_leaf(data, f"g_banks[{bank}].u_bank_sram", False)
        child(back, f"g_slice[{index}].u_port", "VX_hbm3e_rs_slice_backing_port_addr26")
    owner_inputs = {"p2_req_in", "p2_read_rsp_ready", "write_receipt_ready", "mem_req_ready", "mem_rsp_in"}
    owner = child(storage, "u_response_owner", "VX_hbm3e_p2_paired_sector_response_owner",
                  {key: ("input" if key in owner_inputs else "output", len(value))
                   for key, value in owner_bind.items()}, owner_bind)
    return {"creator": "Yosys synthetic unit fixture, not an RTL build", "modules": modules}, (root, banked, storage, owner)


class TopologyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.exact, cls.nodes = build_fixture()

    def verify(self, raw):
        with tempfile.TemporaryDirectory(prefix="p140-topology-unit.") as directory:
            path = Path(directory)/"fixture.json"
            path.write_text(json.dumps(raw), encoding="utf-8")
            return p.validate_topology(path)

    def reject(self, edit, message):
        forged = deepcopy(self.exact)
        edit(forged["modules"])
        with self.assertRaisesRegex(ValueError, message):
            self.verify(forged)

    def test_complete_instance_multiplicity_and_packed_phy(self):
        receipt = self.verify(self.exact)
        self.assertEqual((receipt["root_port_count"], receipt["root_port_bits"]), (55, 7808))
        self.assertEqual((receipt["directory_ram_count"], receipt["stock_data_ram_count"]), (8, 4))
        self.assertEqual((receipt["directory_ram_bits"], receipt["stock_data_ram_bits"]), (4608, 36864))
        self.assertEqual(receipt["retained_memory_count"], 12)
        self.assertEqual(receipt["phy_vector_bit_order"]["phy_cmd_ready"], "lane0_low_bits")
        self.assertEqual(receipt["phy_vector_bit_order"]["phy_cpl_rcode"], "lane0_high_bits")

    def test_missing_and_fake_primitive_rejected(self):
        root = self.nodes[0]
        for token in ("missing_blackbox", "$pretends_to_be_a_primitive"):
            self.reject(lambda modules: modules[root]["cells"].update(
                orphan={"type": token, "connections": {}}), "unresolved cell")

    def test_latches_rejected(self):
        root = self.nodes[0]
        for token in ("$dlatch", "$_DLATCH_P_", "$adlatch", "$sr"):
            self.reject(lambda modules: modules[root]["cells"].update(
                latch={"type": token, "connections": {}}), "reachable latch")

    def test_box_on_reachable_module_rejected(self):
        owner = self.nodes[-1]
        for attr in ("blackbox", "whitebox", "lib_whitebox"):
            self.reject(lambda modules: modules[owner]["attributes"].update({attr: "1"}), "reachable blackbox")

    def test_cycle_rejected(self):
        root = self.nodes[0]
        self.reject(lambda modules: modules[root]["cells"].update(
            nested={"type": root, "connections": {}}), "recursive hierarchy")

    def test_root_width_rejected(self):
        root = self.nodes[0]
        def flatten_bad_width(modules):
            port = modules[root]["ports"]["phy_cpl_rcode"]
            port["bits"] = port["bits"][:-1]
        self.reject(flatten_bad_width, "port ABI mismatch")

    def test_wrong_real_lane_and_wrong_owner_order_rejected(self):
        _, banked, storage, _ = self.nodes
        self.reject(lambda modules: modules[banked]["cells"]["g_lane[1].u_channel"]["connections"]
                    .update(phy_cpl_rcode=[2]*576), "physical channels")
        self.reject(lambda modules: modules[storage]["cells"]["u_response_owner"]["connections"]
                    ["p2_req_in"].reverse(), "concrete lane assignment")

    def test_entire_unpacked_lane_order_reversal_is_not_an_abi_variant(self):
        banked = self.nodes[1]
        def flip(modules):
            cells = modules[banked]["cells"]
            lanes = [cells[f"g_lane[{i}].u_channel"]["connections"] for i in range(4)]
            original = [lane["phy_cmd_token"] for lane in lanes]
            for lane, wrong in zip(lanes, reversed(original)):
                lane["phy_cmd_token"] = wrong
        self.reject(flip, "physical channels")

    def test_disconnected_retained_array_rejected(self):
        ram = next(key for key in self.exact["modules"] if key.startswith(r"$paramod\VX_dp_ram"))
        self.reject(lambda modules: modules[ram]["cells"]["retained_storage"]["connections"]
                    .update(RD_DATA=["x"] * 72), "collected RAM read data/address is not connected")

    def test_wrong_collected_depth_rejected(self):
        ram = next(k for k in self.exact["modules"] if k.startswith(r"$paramod\VX_dp_ram"))
        self.reject(lambda modules: modules[ram]["cells"]["retained_storage"]["parameters"]
                    .update(SIZE="111"), "unexpected real collected RAM geometry")

    def test_stream_fails_duplicate_and_partial(self):
        for text in ('{"modules":{},"modules":{}}', '{"creator":"Yosys",'):
            with self.assertRaises(ValueError):
                reader = p.Stream(io.StringIO(text))
                for _ in reader.members():
                    reader.value()
        self.assertEqual(p.module_role(r"\$paramod\VX_dp_ram\SIZE=8"), "VX_dp_ram")
        self.assertEqual(p.module_role(r"$paramod$not-a-specialization\VX_dp_ram"),
                         r"$paramod$not-a-specialization\VX_dp_ram")


def main():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TopologyTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        return 1
    print(f"PASS p140_clean_paired_buffer_topology_synthetic tests={result.testsRun}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

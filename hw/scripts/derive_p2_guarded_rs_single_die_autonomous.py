#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Attach the frozen autonomous cadence to the original optional P2 backing."""

import argparse
import hashlib
import json
from pathlib import Path
import re


SOURCE = ("VX_p2_guarded_rs_single_die_top.sv",
          "6fb72cd0a26792092bc50e12520c501c88eb9e275776750383c13b6d286b1620")
OWNER = ("VX_hbm3e_rs_background_span_owner.sv",
         "6b1940a152d0888145217726703563fc9062bacdf502adc9dda930336a09386a")
BACKING = ("VX_hbm3e_banked_guarded_rs_p2_backing_top.sv",
           "6357c7f088355d0bd16b815e16f34bf4bb87b40413e37b48dd6116364ea604e7")
PRODUCT = ("VX_p2_guarded_rs_single_die_autonomous_top.sv", "7883f1643311c9663d02a1bd9c923179858e6447586d872fd7a383138d7b0f70")

WINDOW_START, WINDOW_END = 0x2440, 0x2500
LANE_CYCLES, GAP_CYCLES = 1200, 2

CONTROL = tuple("""
    arm_valid arm_ready arm_epoch arm_period_cycles arm_rounds
    disable_valid disable_ready disable_epoch active stopping parked protocol_fault
    round_valid round_ready round_epoch round_index
""".split())
RUN = tuple("""
    span_run_valid span_run_ready span_run_tag span_run_start_addr span_run_end_addr
    span_run_max_attempts span_run_max_lane_cycles span_run_gap_cycles
""".split())
RAW_HANDSHAKE = ("span_rsp_valid", "span_rsp_ready")
AGGREGATE = tuple(("span_rsp_" + suffix) for suffix in """
    tag status start_addr end_addr plan_end_addr target_mask launch_mask receipt_mask
    total_attempted total_clean total_repaired
""".split())
LANES = tuple(("span_rsp_lane_" + suffix) for suffix in """
    status next_addr attempted clean repaired failed_valid failed_addr port_status elapsed_cycles
""".split())
STATUS = ("span_busy", "span_protocol_fault")
FAULT_SOURCES = (
    "!configuration_ok", "media_format_fault", "span_protocol_fault", "guard_protocol_fault",
    "(|owner_protocol_fault)", "(|backing_slice_protocol_fault)", "(|lane_guard_protocol_fault)",
    "(|router_protocol_fault)", "(|patrol_protocol_fault)", "(|phy_protocol_fault)", "(|refresh_overdue)",
)

_OLD_MOUNT = """    // Deliberately no external maintenance RUN or L2 scrub in this profile.
    // The unchanged P97 lane controllers still perform their autonomous REF.
    VX_hbm3e_banked_guarded_rs_p2_backing_top #(
"""
_OLD_SPAN = """        .foreground_busy_hint('0), .span_run_valid(1'b0), `UNUSED_PIN (span_run_ready),
        .span_run_tag('0), .span_run_start_addr('0), .span_run_end_addr('0),
        .span_run_max_attempts('0), .span_run_max_lane_cycles('0), .span_run_gap_cycles('0),
        `UNUSED_PIN (span_busy), .span_protocol_fault, `UNUSED_PIN (span_rsp_valid), .span_rsp_ready(1'b0),
        `UNUSED_PIN (span_rsp_tag), `UNUSED_PIN (span_rsp_status),
        `UNUSED_PIN (span_rsp_start_addr), `UNUSED_PIN (span_rsp_end_addr), `UNUSED_PIN (span_rsp_plan_end_addr),
        `UNUSED_PIN (span_rsp_target_mask), `UNUSED_PIN (span_rsp_launch_mask), `UNUSED_PIN (span_rsp_receipt_mask),
        `UNUSED_PIN (span_rsp_total_attempted), `UNUSED_PIN (span_rsp_total_clean), `UNUSED_PIN (span_rsp_total_repaired),
        `UNUSED_PIN (span_rsp_lane_status), `UNUSED_PIN (span_rsp_lane_next_addr),
        `UNUSED_PIN (span_rsp_lane_attempted), `UNUSED_PIN (span_rsp_lane_clean), `UNUSED_PIN (span_rsp_lane_repaired),
        `UNUSED_PIN (span_rsp_lane_failed_valid), `UNUSED_PIN (span_rsp_lane_failed_addr),
        `UNUSED_PIN (span_rsp_lane_port_status), `UNUSED_PIN (span_rsp_lane_elapsed_cycles),
"""
_PORT = re.compile(r"^    (input|output)\s+wire\s+(?:(\[[^]\n]+\])\s+)?"
                   r"([a-z][a-z0-9_]*)(?: +(\[[^]\n]+\]))?,?$", re.MULTILINE)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def ports(raw):
    header, marker, _ = raw.decode("ascii").partition("\n);\n")
    require(marker, "missing frozen port block")
    entries = _PORT.findall(header)
    by_name = {name: (direction, packed, unpacked) for direction, packed, name, unpacked in entries}
    require(len(entries) == len(by_name), "duplicate frozen wire port")
    return by_name


def decl(shape, name, direction=None):
    original, packed, unpacked = shape
    return " ".join(part for part in (direction or f"{original} wire", packed, name, unpacked) if part)


def connect(pin, wire):
    return f".{pin}" if pin == wire else f".{pin}({wire})"


def alias(pin):
    if pin == "protocol_fault":
        return "patrol_owner_protocol_fault"
    if pin == "span_rsp_tag":
        return "round_span_tag"
    if pin in (*RUN, *RAW_HANDSHAKE):
        return "stock_" + pin
    if pin.startswith("span_rsp_"):
        return "round_" + pin.removeprefix("span_rsp_")
    if pin == "fabric_protocol_fault":
        return "patrol_input_fault"
    return pin


def edits_for(owner, backing):
    require(sha(owner) == OWNER[1] and sha(backing) == BACKING[1], "exact owner or backing bytes changed")
    op, bp = ports(owner), ports(backing)
    common = ("clk", "reset", "media_open", "fabric_protocol_fault")
    stock = (*RUN, *RAW_HANDSHAKE, *AGGREGATE)
    require(set(op) == set((*common, *CONTROL, *stock)), "owner ABI changed")
    require(all(op[n][0] != bp[n][0] and op[n][1:] == bp[n][1:] for n in stock),
            "connected backing or owner width/direction changed")
    require(all(bp[n][0] == "output" for n in (*AGGREGATE, *LANES, *STATUS)),
            "raw report is not backed by original P97 outputs")

    # Public cadence controls come from the unchanged owner ABI. Report
    # fields, including each unpacked lane, retain the actual backing ABI.
    exposed = [decl(op[n], alias(n)) for n in CONTROL]
    exposed.extend(decl(bp[n], alias(n)) for n in ("span_busy", *AGGREGATE, *LANES))
    old_tail = "    output wire [3:0] patrol_protocol_fault\n);"
    new_tail = "    output wire [3:0] patrol_protocol_fault,\n\n"
    new_tail += "    // Only round_valid qualifies the original held span report.\n"
    new_tail += "    " + ",\n    ".join(exposed) + "\n);"

    hidden = "\n".join("    " + decl(bp[n], alias(n), "wire") + ";" for n in (*RUN, *RAW_HANDSHAKE))
    setup = (
        "    // No cadence state is in the coherent request or receipt path.\n"
        "    // Faults fence autonomous admission, not existing coherent debt.\n"
        + hidden + "\n"
        + "    wire patrol_input_fault =\n        "
        + "\n        || ".join(FAULT_SOURCES) + ";\n\n"
        + "    VX_hbm3e_rs_background_span_owner #(\n"
        + f"        .WINDOW_BASE(33'h{WINDOW_START:09x}), .WINDOW_END(33'h{WINDOW_END:09x}),\n"
        + f"        .MAX_LANE_CYCLES(32'd{LANE_CYCLES}), .LANE_GAP_CYCLES(16'd{GAP_CYCLES})\n"
        + "    ) u_cadence (\n"
        + "        " + ",\n        ".join(connect(n, alias(n)) for n in (*common, *CONTROL, *stock))
        + "\n    );\n\n"
        + "    // L2 scrub remains disabled. P97 still owns native refresh,\n"
        + "    // actual same-lane foreground pressure, and guarded repair.\n"
        + "    VX_hbm3e_banked_guarded_rs_p2_backing_top #(\n"
    )
    span_pins = ",\n        ".join(connect(n, alias(n)) for n in (*RUN, *STATUS, *RAW_HANDSHAKE, *AGGREGATE, *LANES))
    updated_span = "        .foreground_busy_hint('0),\n        " + span_pins + ",\n"
    return tuple((a.encode("ascii"), b.encode("ascii")) for a, b in (
        (f"module {SOURCE[0][:-3]} (\n", f"module {PRODUCT[0][:-3]} (\n"),
        (old_tail, new_tail),
        (_OLD_MOUNT, setup),
        (_OLD_SPAN, updated_span),
    ))


def splice(raw, edits, *, invert=False):
    pairs = reversed(edits) if invert else edits
    for old, new in pairs:
        if invert:
            old, new = new, old
        require(raw.count(old) == 1 and new not in raw, "missing or ambiguous exact projection anchor")
        raw = raw.replace(old, new, 1)
    return raw


def project(source, owner, backing):
    require(sha(source) == SOURCE[1], "exact coherent mount bytes changed")
    edits = edits_for(owner, backing)
    output = splice(source, edits)
    require(sha(output) == PRODUCT[1], "projected bytes differ from the sealed product")
    require(splice(output, edits, invert=True) == source, "projection did not restore exact old bytes")
    mask = sum(1 << ((addr >> 6) & 3) for addr in range(WINDOW_START, WINDOW_END, 64))
    manifest = {
        "format_version": 1,
        "recipe": "p152-p2-autonomous-guarded-rs",
        "sources": dict((SOURCE, OWNER, BACKING)),
        "artifact": {"file": PRODUCT[0], "sha256": PRODUCT[1], "bytes": len(output)},
        "inverse_verified": True,
        "edit_count": len(edits),
        "owner_connections": 4 + len(CONTROL) + len(RUN) + len(RAW_HANDSHAKE) + len(AGGREGATE),
        "passthrough_round_payload_fields": len(AGGREGATE) + len(LANES),
        "scheduler_only_fault_sources": list(FAULT_SOURCES),
        "foreground_busy_hint_external": 0,
        "window": {"start": WINDOW_START, "end": WINDOW_END, "target_lane_mask": mask,
                   "max_attempts": (WINDOW_END - WINDOW_START) // 64,
                   "max_lane_cycles": LANE_CYCLES, "lane_gap_cycles": GAP_CYCLES},
    }
    return output, manifest


def read_exact(path, pin):
    require(path.name == pin[0] and path.is_file() and path.resolve(strict=True) == path,
            f"supply canonical explicit {pin[0]}")
    return path.read_bytes()


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    for flag in ("source", "owner", "backing"):
        parser.add_argument("--" + flag, required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out-dir", type=Path)
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        output, manifest = project(read_exact(args.source, SOURCE), read_exact(args.owner, OWNER),
                                   read_exact(args.backing, BACKING))
        if args.out_dir is not None:
            require(args.out_dir.parent.resolve(strict=True) == args.out_dir.parent,
                    "output parent must be an existing canonical directory")
            args.out_dir.mkdir()
            with (args.out_dir / PRODUCT[0]).open("xb") as stream:
                stream.write(output)
    except (OSError, ValueError) as error:
        parser.exit(2, f"P152 projection: {error}\n")
    print(json.dumps(manifest, sort_keys=True))


if __name__ == "__main__":
    main()

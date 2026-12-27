
# SPDX-License-Identifier: Apache-2.0
"""Host tiling and checked K reduction over fresh paired model processes."""

from dataclasses import asdict
from pathlib import Path
from time import monotonic
import uuid

from . import digest, require
from .model import open_model, read_bytes
from .monitor import check_events
from .reference import Mismatch, check_dense, check_tile, generate
from .tiles import Reduction, TILE_VALUES, gzip_member, pack
from .transport import run_child
from .wire import FIRST, SECOND, decode_frame

PAIR_SECONDS = 90
JOB_SECONDS = 600


class DeviceFailure(ValueError):
    pass


def operands(shape, args):
    a = read_bytes(args.a, shape.m * shape.k, exact=True)
    b = read_bytes(args.b, shape.k * shape.n, exact=True)
    if args.seed is not None:
        require((a, b) == generate(shape, args.seed), "A or B differs from the supplied example seed")
    return a, b


def accounting():
    return dict(starts=0, confirmed_resets=0, submitted_bytes=0, decoded_bytes=0,
                cycles=0, phy_reads=0, phy_writes=0, phy_paid=0, corrections=0, read_errors=0,
                complete_pairs=0, checked_tiles=0, checked_padding_tiles=0, useful_ops=0,
                padding_ops=0, elapsed_children_ns=0)


def _slot(shape, tile, image, member, identity, begin):
    rows, depth, cols = tile.extent(shape) if tile else (0, 0, 0)
    return dict(identity=asdict(identity), origin=asdict(tile) if tile else None,
                logical=dict(m=rows, k=depth, n=cols), padding=tile is None,
                useful_ops=2*rows*depth*cols, input_sha256=digest(image), source_begin=begin,
                gzip_bytes=len(member), gzip_sha256=digest(member), deflate_type=(member[10] >> 1) & 3)


def _launch(model, path, members, run, totals, deadline):
    path.mkdir(mode=0o700)
    inputs = tuple(zip(("first.gz", "second.gz"), members, strict=True))
    for name, member in inputs:
        with (path / name).open("xb") as stream:
            stream.write(member)
    argv = [str(model.path), "--framed-results", "--codec", "gzip", "--second-gzip-input", "second.gz",
            *model.profile.options(), "--audit-second-host-pins", "--audit-second-verify-pins",
            "--audit-second-write-pins", "first.gz"]
    remaining = deadline - monotonic()
    require(remaining > 0, "matrix job time limit exceeded")
    child = run_child(argv, path, model.fd, min(remaining, PAIR_SECONDS))
    totals["starts"] += 1
    totals["submitted_bytes"] += sum(map(len, members))
    totals["elapsed_children_ns"] += child.elapsed_ns
    run.update(argv=child.argv, elapsed_ns=child.elapsed_ns, exit_code=child.exit_code,
               stdout_bytes=len(child.stdout), stdout_sha256=digest(child.stdout),
               stderr_bytes=len(child.stderr), stderr_sha256=digest(child.stderr),
               unverified_stdout_hex=child.stdout.hex(),
               diagnostic_tail=child.stderr[-2048:].decode("ascii", errors="backslashreplace"))
    for name, data in (("stdout.bin", child.stdout), ("stderr.log", child.stderr)):
        with (path / name).open("xb") as stream:
            stream.write(data)
    for name, member in inputs:
        require(read_bytes(path / name, len(member), exact=True) == member, f"changed submitted member: {name}")
    if child.failure:
        run["outcome"] = "transport_error"
        raise ValueError(child.failure)
    if child.exit_code not in (0, 2):
        run["outcome"] = "signal" if child.exit_code < 0 else "process_error"
        raise ValueError(f"model exited with {child.exit_code}: {child.stderr[-1024:]!r}")
    return child


def verified_write_digest(shape, a, b, tile, events):
    """Check the earlier paid second write even if its later read failed."""
    data = bytes.fromhex(events["SECOND_WRITEBACK"]["tile"])
    check_tile(shape, a, b, tile, TILE_VALUES.unpack(data))
    return digest(data)


def _pair(shape, a, b, tiles, model, directory, reduction, report, deadline):
    images = tuple(pack(shape, a, b, t) for t in tiles)
    members = tuple(gzip_member(image, report["encoding"]) for image in images)
    pair = len(report["runs"]) + 1
    name = f"pair-{pair:04d}"
    slots = [_slot(shape, *args) for args in zip(
        tiles, images, members, (FIRST, SECOND), (0x25f, 0x240), strict=True)]
    if report["encoding"] == "tail":
        for slot, member in zip(slots, members, strict=True):
            slot["deflate_blocks"] = {0: ["stored", "fixed"], 1: ["stored"], 3: ["fixed"]}[member[10] & 7]
    run = dict(pair=pair, run_id=uuid.uuid4().hex, slots=slots, outcome="launch_error")
    report["runs"].append(run)
    totals = report["observed"]
    child = _launch(model, directory / name, members, run, totals, deadline)
    run["outcome"] = "invalid_response"
    failed = child.exit_code == 2
    try:
        if failed:
            require(not child.stdout, "device failure leaked binary output")
            payload = None
        else:
            values = decode_frame(child.stdout)
            for i, (tile, cells) in enumerate(zip(tiles, values, strict=True)):
                slots[i]["payload_sha256"] = digest(TILE_VALUES.pack(*cells))
                check_tile(shape, a, b, tile, cells)
            payload = child.stdout[136:]
        events = check_events(child.stderr, model.profile, members, images[1], payload, failed)
        if failed:
            i = 1
            run["audited_write_sha256"] = verified_write_digest(shape, a, b, tiles[i], events)
    except Mismatch as error:
        run["outcome"] = "write_audit_mismatch" if failed else "tile_mismatch"
        error.detail.update(pair=pair, slot=i+1, packed_hex=images[i].hex(),
                            gzip_pair_hex=[m.hex() for m in members], argv=child.argv)
        raise
    del run["unverified_stdout_hex"], run["diagnostic_tail"]
    run["events"] = events
    totals["confirmed_resets"] += 1
    totals["decoded_bytes"] += sum(map(len, images))
    for key in ("cycles", "phy_reads", "phy_writes", "phy_paid"):
        totals[key] += events["SIM"][key]
    totals["corrections"] += events["SECOND_READBACK"]["corrected"] + events["SECOND_RESULT_VERIFY"]["corrected"]
    totals["read_errors"] += events["SECOND_VERIFY_PHY"]["read_error"]
    if failed:
        run["outcome"] = "device_failure"
        raise DeviceFailure(f"pair {pair}: failed second result read, status 5, zero binary output")
    for slot, tile, cells in zip(slots, tiles, values, strict=True):
        reduction.add(tile, cells)
        totals["checked_tiles" if tile else "checked_padding_tiles"] += 1
        totals["useful_ops"] += slot["useful_ops"]
        totals["padding_ops"] += 512 - slot["useful_ops"]
    run["outcome"] = "complete"
    totals["complete_pairs"] += 1


def execute(args, shape, directory: Path, report):
    useful = 2 * shape.m * shape.k * shape.n
    report.update(shape=asdict(shape), encoding=args.encoding, seed=args.seed,
                  plan=dict(useful_tiles=shape.count, padding_tiles=shape.count % 2, pairs=shape.pairs,
                            useful_ops=useful, padding_ops=1024 * shape.pairs - useful,
                            pair_timeout_s=PAIR_SECONDS, job_timeout_s=JOB_SECONDS),
                  trace_dir=str(directory) if args.trace_dir else None)
    a, b = operands(shape, args)
    report["operands"] = dict(a_sha256=digest(a), b_sha256=digest(b), a_bytes=len(a), b_bytes=len(b))
    reduction = Reduction(shape)
    with open_model(args.model) as model:
        report["model"] = model.identity
        plan = iter(shape.plan())
        deadline = monotonic() + JOB_SECONDS
        for tiles in zip(plan, plan, strict=True):
            _pair(shape, a, b, tiles, model, directory, reduction, report, deadline)
    output = reduction.finish()
    try:
        check_dense(shape, a, b, output)
    except Mismatch as error:
        row, col = error.detail["row"], error.detail["column"]
        error.detail["packed_depths"] = [pack(shape, a, b, t).hex() for t in shape.plan() if t and
                                         t.row <= row < t.row + 4 and t.col <= col < t.col + 4]
        raise
    totals = report["observed"]
    require(totals["complete_pairs"] == shape.pairs and totals["useful_ops"] == useful
            and totals["padding_ops"] == report["plan"]["padding_ops"], "incomplete operation ledger")
    return output

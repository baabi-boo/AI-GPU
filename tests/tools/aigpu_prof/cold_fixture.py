# SPDX-License-Identifier: Apache-2.0
"""Synthetic host-only file fixtures, never a model receipt or an RTL measurement."""

from dataclasses import asdict
import struct
from pathlib import Path

from sw.tools.dxa_int8_gemm.dxa_gemm import wire
from sw.tools.dxa_int8_gemm.dxa_gemm.tiles import Shape, gzip_member, pack
from tools.aigpu_prof.records import digest, json_bytes


def _beats(start, size):
    result = []
    for width in (8, 4, 2, 1):
        while size >= width and start % width == 0:
            result.append(start // 64)
            size -= width
            start += width
        if size and start % width:
            break
    if size:
        result.append(start // 64)
        result.extend(_beats(start + 1, size - 1))
    return result


def _ecc(data):
    encoded = bytearray()
    for (value,) in struct.iter_unpack("<Q", data):
        index = 0
        parity = 0
        bits = 0
        for p in range(1, 72):
            if p & (p - 1):
                if value & 1 << index:
                    bits |= 1 << (p - 1)
                    parity ^= p
                index += 1
        for i in range(7):
            if parity & (1 << i):
                bits |= 1 << ((1 << i) - 1)
        bits |= (bits.bit_count() % 2) << 71
        encoded.extend(bits.to_bytes(9, "little"))
    return encoded.hex()


def _events(members, image, data, failed):
    reads = _beats(607, len(members[0])) + _beats(576, len(members[1]))
    token = ((10 + sum(beat % 2 for beat in reads)) % 8) * 8
    tag = dict(install_tag=181, write_tag=98, read_tag=85, close_tag=136)
    paid = dict(accepted=1, paid=1, held=11, timeout=0)
    scope = dict(epoch=wire.EPOCH + 1, prepare_id=wire.PREPARE + 1)
    task = dict(**scope, desc=36)
    quiet = dict(phy_reads=0, phy_writes=0, phy_paid=0)
    count = 23 if failed else 25
    word = _ecc(data)
    status = int(failed)
    good = 64 if not failed else 0
    events = dict(
        SIM=dict(outcome="device_failure" if failed else "complete", cycles=3000, commands=count,
                 host_paid=count - 7, phy_writes=8, phy_reads=8 + len(reads), phy_paid=16 + len(reads),
                 media_idle=1, undrained=0, verified_bytes=good, write_closed=1, prepare_held=11,
                 boot_held=11, verify_held=11, timed_out=0),
        PAYLOAD=dict(paid=1, held=11, epoch=wire.EPOCH, descriptor=114, dst=768, export_tag=155, verify_tag=135),
        IMPORT=dict(status=0, de_status=0, gzip_status=0, tmem_paid=3, rows=3),
        LEASE_CLOSE=dict(paid=1, held=11, prepare_id=wire.PREPARE, epoch=wire.EPOCH, descriptor=114,
                         status=0, stock_seen=3, live_payload_samples=12, boundary_live=1,
                         early_departure=0, close_timeout=0),
        SOURCE_CLOSE=dict(paid=1, held=11, boot_id=wire.EPOCH, epoch=wire.EPOCH,
                          lease_boundary_live=1, early_departure=0, timeout=0),
        BOOT_REARM=dict(**paid, raw_paid=1, raw_boot_id=scope["epoch"], boot_id=scope["epoch"],
                        committed=3, verified=3, early_blocked=12),
        SECOND_LEASE=dict(paid=1, raw_paid=1, raw_prepare_id=scope["prepare_id"], live=1, held=11,
                          prepare_id=scope["prepare_id"], status=0, stock_seen=3, alloc=0, query=0, timeout=0),
        SECOND_IMPORT=dict(**paid, epoch=scope["epoch"], tag=163, status=0, tmem_paid=3,
                           write_mask=65535, lease_live=1),
        SECOND_READBACK=dict(**paid, **scope, tag=64, status=0, stock_paid=3, corrected=0, rows=image.hex()),
        SECOND_WRITEBACK=dict(**paid, epoch=scope["epoch"], desc=36, status=0, st_paid=1, st_status=0,
                              mask=255, tile=data.hex()),
        SECOND_RESULT_READBACK=dict(**paid, **task, tag=82, status=0, ld_paid=1, ld_status=0, ce=0, ue=0,
                                    row=data.hex()),
        SECOND_RESULT_AUTH=dict(**paid, **task, tag=181, status=0, cfg_paid=1, cfg_status=0),
        SECOND_WRITE_CLOSE_INSTALL=dict(paid=1, status=0, tag=181, enable=1, read=0, write=1, base=832, end=896),
        SECOND_RESULT_WRITE=dict(**paid, **task, tag=98, dst=832, status=0, write_paid=1, write_status=0,
                                 primary_commits=1, second_accepted=1, second_commits=1, second_errors=status),
        SECOND_RESULT_WRITE_PHY=dict(beat=13, captured=1, paid_writes=1, paid_reads=1, injected_write_errors=0,
                                     scope_probe=0, fault_retired=0, codeword=word),
        SECOND_VERIFY_INSTALL=dict(paid=1, status=0, tag=21, enable=1, read=1, write=0, base=832, end=896),
        SECOND_VERIFY_PHY=dict(issued=1, paid=1, beat=13, lane=1, bank=0, row=0, column=6, token=token,
                               return_token=token, read_error=status, accepted_reads=1, paid_reads=1,
                               committed_writes=1, injected_read_errors=status,
                               codeword=bytes(72).hex() if failed else word),
        SECOND_VERIFY_REVOKE=dict(paid=1, status=1, tag=117, enable=0, read=0, write=0, base=0, end=0),
        SECOND_RESULT_VERIFY=dict(**paid, **task, write_tag=98, read_tag=85, dst=832, status=status,
                                  cfg_install_paid=1, read_paid=1, cfg_revoke_paid=1, read_status=status * 5,
                                  corrected=0, verified_bytes=good, alias_denied=0, fault_retired=0,
                                  data="" if failed else data.hex()),
        SECOND_WRITE_CLOSE_REVOKE=dict(paid=1, status=1, tag=136, enable=0, read=0, write=0, base=0, end=0),
        SECOND_RESULT_WRITE_CLOSE=dict(**paid, **task, **tag, **quiet, base=832, end=896, status=0,
                                       cfg_paid=1, cfg_status=1, fenced=1, closed=1, allocation_live=1,
                                       fault_retired=0, probe=0, maintenance=1, host_packets=0),
        SECOND_HOST=dict(**paid, **task, **tag, **quiet, visible=1, dst=832, read_revoke_paid=1,
                         write_revoke_paid=1, write_close_paid=1, allocation_live=1, replay_blocked=4,
                         alias_denied=0, probe=0, fault_retired=0),
        SECOND_HOST_DATA=dict(visible="" if failed else data.hex(), paid="" if failed else data.hex()),
    )
    if failed:
        for key in ("SECOND_WRITE_CLOSE_REVOKE", "SECOND_RESULT_WRITE_CLOSE", "SECOND_HOST"):
            events[key] = dict.fromkeys(events[key], 0)
    return events


def _pair(folder, number, shape, a, b, tiles, encoding, failed, dot):
    folder.mkdir()
    slots = []
    members = []
    frame = bytearray(struct.pack("<8sHHI", b"DXARSLT1", 1, 2, 92))
    for index, (tile, role) in enumerate(zip(tiles, (wire.FIRST, wire.SECOND))):
        image = pack(shape, a, b, tile)
        member = gzip_member(image, encoding)
        members.append(member)
        (folder / ("first.gz", "second.gz")[index]).write_bytes(member)
        m, k, n = tile.extent(shape) if tile else (0, 0, 0)
        cells = [dot(tile.row + i, tile.col + j, tile.depth, k) if i < m and j < n else 0
                 for i in range(4) for j in range(4)]
        payload = struct.pack("<16i", *cells)
        frame.extend(struct.pack("<6BHIIQHH", role.slot, role.desc, role.install, role.write, role.read,
                                 role.close, 0, role.epoch, role.prepare, role.destination, 64, 0))
        frame.extend(payload)
        slot = dict(origin=asdict(tile) if tile else None, padding=tile is None, identity=asdict(role),
                    logical=dict(m=m, k=k, n=n), useful_ops=2 * m * k * n, input_sha256=digest(image),
                    gzip_sha256=digest(member), gzip_bytes=len(member), deflate_type=member[10] >> 1 & 3,
                    source_begin=(607, 576)[index])
        if encoding == "tail":
            slot["deflate_blocks"] = {0: ["stored", "fixed"], 1: ["stored"], 3: ["fixed"]}[member[10] & 7]
        if not failed:
            slot["payload_sha256"] = digest(payload)
        slots.append(slot)
    events = _events(members, image, payload, failed)
    if failed:
        frame.clear()
    stderr = "".join("DXA_COLD_KPAIR_" + label + " " + " ".join(f"{k}={v}" for k, v in fields.items()) + "\n"
                     for label, fields in events.items()).encode("ascii")
    (folder / "stdout.bin").write_bytes(frame)
    (folder / "stderr.log").write_bytes(stderr)
    entry = dict(pair=number, run_id=f"{number:032x}", outcome=events["SIM"]["outcome"], exit_code=2 if failed else 0,
                 stdout_bytes=len(frame), stdout_sha256=digest(frame), stderr_bytes=len(stderr), stderr_sha256=digest(stderr),
                 events=events, elapsed_ns=10000 * number, slots=slots)
    if failed:
        entry["audited_write_sha256"] = digest(payload)
    return entry


def fixture(root: Path, m=3, k=17, n=5, encoding="stored", fail=None):
    shape = Shape(m, k, n)
    a = bytes((19 + i * 119) % 256 for i in range(m * k))
    b = bytes((91 + i * 53) % 256 for i in range(k * n))
    aa, bb = memoryview(a).cast("b"), memoryview(b).cast("b")

    def dot(i, j, p, width):
        return sum(aa[k * i + u] * bb[n * u + j] for u in range(p, p + width))

    traces = root / "traces"
    traces.mkdir()
    runs = []
    plan = iter(shape.plan())
    for number in range(1, shape.pairs + 1):
        runs.append(_pair(traces / f"pair-{number:04d}", number, shape, a, b, (next(plan), next(plan)),
                          encoding, number == fail, dot))
        if number == fail:
            break
    complete = runs if fail is None else runs[:-1]
    delivered = [slot for r in complete for slot in r["slots"]]
    ops = sum(slot["useful_ops"] for slot in delivered)
    commands = {k: sum(r["events"]["SIM"][k] for r in runs) for k in ("cycles", "phy_writes", "phy_reads", "phy_paid")}
    dummy = sum(slot["padding"] for slot in delivered)
    elapsed = sum(r["elapsed_ns"] for r in runs)
    totals = dict(**commands, starts=len(runs), confirmed_resets=len(runs), decoded_bytes=256 * len(runs),
                  submitted_bytes=sum(s["gzip_bytes"] for r in runs for s in r["slots"]), elapsed_children_ns=elapsed,
                  read_errors=int(fail is not None), corrections=0, complete_pairs=len(complete), useful_ops=ops,
                  padding_ops=512 * len(delivered) - ops, checked_tiles=len(delivered) - dummy, checked_padding_tiles=dummy)
    output = b"" if fail else b"".join(struct.pack("<i", dot(i, j, 0, k)) for i in range(m) for j in range(n))
    if not fail:
        (root / "C.i32le").write_bytes(output)
    job = dict(format="dxa-int8-gemm-v1", shape=asdict(shape), encoding=encoding,
               plan=dict(useful_tiles=shape.count, padding_tiles=shape.count % 2, pairs=shape.pairs,
                         useful_ops=2*m*k*n, padding_ops=1024*shape.pairs - 2*m*k*n),
               operands=dict(a_bytes=len(a), b_bytes=len(b), a_sha256=digest(a), b_sha256=digest(b)),
               runs=runs, outcome=runs[-1]["outcome"], partial=fail is not None, elapsed_host_ns=elapsed + 26000,
               first_mismatch=None, build_time_included=False, observed=totals, tool=dict(sha256="2"*64),
               model=dict(profile="aigpu-b2-tile", xlen=64, options=["--second-result-host"],
                          source_head="d"*40, elf_sha256="3"*64),
               output_bytes=len(output), output_sha256=None if fail else digest(output))
    (root / "report.json").write_bytes(json_bytes(job))
    return job

# SPDX-License-Identifier: Apache-2.0
"""Host-only differential, framing, admission and process-supervision checks."""

import binascii
from contextlib import redirect_stderr, redirect_stdout
import gzip
import io
import json
import os
from pathlib import Path
import signal
import struct
import subprocess
import sys
import tempfile
from unittest.mock import patch

from dxa_int8_cases import (Case, check_member, check_packed, check_request, check_slot, check_tail,
                            compare_dense, directed, need, random_cases, seeded, sha, smoke)
from dxa_gemm import cli
from dxa_gemm.model import check_stage_metadata, load_receipt
from dxa_gemm.monitor import Events, _cfg_schedule, _error_revoke, _serialize, _verify_token, fragments
from dxa_gemm.reference import Mismatch, check_dense, check_tile
from dxa_gemm.tiles import Reduction, Shape, Tile, gzip_member, pack
from dxa_gemm.transport import run_child
from dxa_gemm.wire import check_codeword, decode_frame


def _reject(call, message, error=ValueError):
    try:
        call()
    except error as exc:
        need(message in str(exc), f"wrong rejection, expected {message!r}, got {exc!r}")
        return exc
    raise AssertionError(f"expected rejection containing {message!r}")


def _frame(first, second):
    header = b"DXARSLT1" + bytes.fromhex("0100 0200 5c000000")
    a = bytes.fromhex("0172009b8700 0000 3190e015 00000000 0003000000000000 4000 0000")
    b = bytes.fromhex("0224b5625588 0000 3290e015 eb0b2a1e 4003000000000000 4000 0000")
    return header + a + struct.pack("<16i", *first) + b + struct.pack("<16i", *second)


def _case(case):
    shape = Shape(*case.dims)
    pairs = case.positions()
    need(shape.count == len(pairs), "wrong useful tile count")
    if len(pairs) % 2:
        pairs.append(None)
    plan = list(shape.plan())
    need([None if t is None else (t.row, t.col, t.depth) for t in plan] == pairs,
         f"wrong plan for {case.name}")
    reduction = Reduction(shape)
    compressed = 0
    fixed_blocks = 0
    for first in range(0, len(plan), 2):
        slots = []
        for index in (first, first+1):
            image = pack(shape, case.a, case.b, plan[index])
            slots.append(check_packed(case, pairs[index], image))
            members = [gzip_member(image, e) for e in ("stored", "fixed")]
            for member in members:
                need(18 < len(member) <= 161 and gzip.decompress(member) == image
                     and member[:10] == bytes.fromhex("1f8b08000000000000ff")
                     and struct.unpack("<II", member[-8:]) == (binascii.crc32(image), 128),
                     f"{case.name}: invalid member")
            saved, fixed = members
            check_member(image, saved, "stored")
            check_member(image, fixed, "fixed")
            check_tail(image, gzip_member(image, "tail"))
            need(len(saved) == 151 and saved[10:15] == bytes.fromhex("0180007fff")
                 and saved[15:-8] == image, "stored gzip bytes changed")
            compressed += len(fixed)
            fixed_blocks += int((fixed[10] & 7) == 3 and len(fixed) < len(saved))
        got = decode_frame(_frame(*slots))
        need(got == tuple(slots), "wrong payload byte order or sign")
        for i, values in enumerate(got):
            tile = plan[first + i]
            check_tile(shape, case.a, case.b, tile, values)
            reduction.add(tile, values)
    output = reduction.finish()
    check_dense(shape, case.a, case.b, output)
    compare_dense(case, output)
    return dict(name=case.name, m=case.m, k=case.k, n=case.n, seed=case.seed,
                sha256=sha(output), useful_tiles=shape.count, padding_tiles=len(plan) - shape.count,
                fixed_member_bytes=compressed, smaller_fixed_blocks=fixed_blocks)


def _tails():
    # Every zero-run length, including both edges of the 64-byte segment.
    forms = {"stored": 0, "fixed": 0, "stored+fixed": 0}
    for count in range(129):
        image = bytes(range(1, 129-count)) + bytes(count)
        member = gzip_member(image, "tail")
        need(member == gzip_member(image, "tail"), "unstable tail encoding")
        forms["+".join(check_tail(image, member))] += 1
    need(all(forms.values()), "missing tail encoding path")
    image = bytes(range(1, 65)) + bytes(64)
    for wrong in ("stored", "tail"):
        _reject(lambda: check_member(image, gzip_member(image, wrong), "fixed"), "wrong fixed", AssertionError)
    for other in ("stored", "fixed"):
        _reject(lambda: check_tail(image, gzip_member(image, other)), "stored prefix", AssertionError)
    _reject(lambda: check_tail(image, gzip_member(image, "tail") + b"\0"), "trailing bytes", AssertionError)
    return forms


def _accounting():
    case = Case("metadata", 1, 1, 1, b"\0", b"\0")
    image, payload = bytes(128), bytes(64)
    command = (1, 114, 0, 155, 135, 0, 0, 367038513, 0, 768, 64, 0)
    member = gzip_member(image, "stored")
    slot = dict(origin=dict(row=0, col=0, depth=0), logical=dict(m=1, k=1, n=1),
                identity=dict(slot=1, desc=114, install=0, write=155, read=135, close=0,
                              epoch=367038513, prepare=0, destination=768),
                source_begin=607, input_sha256=sha(image), gzip_sha256=sha(member), padding=False,
                gzip_bytes=len(member), deflate_type=0, useful_ops=2, payload_sha256=sha(payload))

    def inspect(fields):
        check_slot(case, (0, 0, 0), fields, command, image, member, payload)

    inspect(slot)
    mutations = dict(logical=dict(m=99, k=0, n=40), identity={}, deflate_type=False, useful_ops=0,
                     origin=dict(row=False, col=0, depth=0))
    for key, value in mutations.items():
        _reject(lambda: inspect(slot | {key: value}), "inconsistent slot metadata", AssertionError)
    argv = ["--encoding", "stored"]
    request = dict(argv=argv, encoding="stored", seed=None, shape=slot["logical"],
                   operands=dict(a_sha256=sha(case.a), b_sha256=sha(case.b), a_bytes=1, b_bytes=1),
                   runs=[dict(elapsed_ns=11)], elapsed_host_ns=12, observed=dict(elapsed_children_ns=11))
    check_request(case, argv, request, 13)
    for wrong in (dict(argv=[]), dict(encoding="fixed")):
        _reject(lambda: check_request(case, argv, request | wrong, 13), "caller identity", AssertionError)
    for wrong in (dict(runs=[dict(elapsed_ns=True)]), dict(elapsed_host_ns=14),
                  dict(observed=dict(elapsed_children_ns=10))):
        _reject(lambda: check_request(case, argv, request | wrong, 13), "timing", AssertionError)


def _framing():
    case = next(smoke())
    shape = Shape(*case.dims)
    tiles = list(shape.plan())
    slots = [check_packed(case, origin, pack(shape, case.a, case.b, tile))
             for origin, tile in zip(case.positions(), tiles, strict=True)]
    frame = _frame(*slots)
    need(decode_frame(frame) == tuple(slots), "valid frame refused")
    invalid_lengths = [frame[:i] for i in range(200)] + [frame + b"\x00", frame[44:108]]
    for corrupt in invalid_lengths:
        _reject(lambda: decode_frame(corrupt), "exactly 200")
    for corrupt in (frame[:16] + frame[108:] + frame[16:108], frame[:108] + frame[16:108]):
        _reject(lambda: decode_frame(corrupt), "identity or order")
    envelope = 0
    payload = 0
    for offset in range(len(frame)):
        for bit in range(8):
            corrupt = bytearray(frame)
            corrupt[offset] ^= 1 << bit
            if offset < 44 or 108 <= offset < 136:
                reason = "header" if offset < 16 else "slot"
                _reject(lambda: decode_frame(corrupt), reason)
                envelope += 1
                continue
            slot = int(offset >= 136)
            cell = (offset - (136 if slot else 44)) // 4
            values = decode_frame(corrupt)[slot]
            error = _reject(lambda: check_tile(shape, case.a, case.b, tiles[slot], values), "cell", Mismatch)
            need((error.detail["row"], error.detail["column"]) == (cell // 4, slot*4 + cell%4),
                 "wrong first mismatch")
            payload += 1
    data = list(slots[0])
    for row in range(0, 16, 4):
        data[row], data[row+1] = data[row+1], data[row]
    need(sum(data) == sum(slots[0]) and data[0] != slots[0][0], "weak aggregate-sum mutation")
    exchanged = decode_frame(_frame(data, slots[1]))[0]
    _reject(lambda: check_tile(shape, case.a, case.b, tiles[0], exchanged), "cell [0,0]", Mismatch)
    actual = case.exact()
    swapped = actual[4:8] + actual[:4] + actual[8:]
    _reject(lambda: check_dense(shape, case.a, case.b, swapped), "cell [0,0]", Mismatch)
    wrong_order = b"".join(actual[i:i+4][::-1] for i in range(0, len(actual), 4))
    _reject(lambda: check_dense(shape, case.a, case.b, wrong_order), "cell [0,0]", Mismatch)
    other = seeded("other", *case.dims, 247)
    stale = decode_frame(_frame(*slots))
    for tile, values in zip(tiles, stale, strict=True):
        _reject(lambda: check_tile(shape, other.a, other.b, tile, values), "cell", Mismatch)
    return dict(length=len(invalid_lengths), record_order=2, envelope_bits=envelope,
                payload_bits=payload, sum_preserving=2, dense_endian=1, stale_payload=2)


def _secded():
    data = bytes(range(64))
    words = bytearray()
    for lane in range(8):
        bits = [0]*73
        payload = int.from_bytes(data[lane*8:lane*8+8], "little")
        checks = (1, 2, 4, 8, 16, 32, 64)
        for position in range(1, 72):
            if position not in checks:
                bits[position] = payload % 2
                payload //= 2
        for check in checks:
            bits[check] = sum(v for i, v in enumerate(bits) if i & check) % 2
        bits[72] = sum(bits) % 2
        words.extend(sum(bit << i for i, bit in enumerate(bits[1:])).to_bytes(9, "little"))
    check_codeword(words, data)
    _reject(lambda: check_codeword(words, data[::-1]), "differs")
    for bit in range(576):
        corrupt = words.copy()
        corrupt[bit//8] ^= 1 << (bit % 8)
        _reject(lambda: check_codeword(corrupt, data), "unclean")
        corrupt[bit//8] ^= 1 << ((bit+1) % 8)
        _reject(lambda: check_codeword(corrupt, data), "unclean")
    return dict(codeword_lane_order=1, codeword_single_bit=576, codeword_double_bit=576)


def _reduction():
    zero = [0]*16
    first = Tile(0, 0, 0)
    missing = Reduction(Shape(1, 17, 1))
    _reject(lambda: missing.add(Tile(0, 0, 16), zero), "reordered")
    missing.add(first, zero)
    _reject(lambda: missing.add(first, zero), "duplicate")
    _reject(missing.finish, "incomplete")
    odd = Reduction(Shape(1, 1, 1))
    _reject(lambda: odd.add(None, zero), "padding")
    odd.add(first, zero)
    _reject(odd.finish, "incomplete")
    _reject(lambda: odd.add(None, [1]*16), "padding")
    odd.add(None, zero)
    need(odd.finish() == bytes(4), "valid dummy partner rejected")
    _reject(lambda: odd.add(None, zero), "padding")
    for value in (2**31, -2**31-1):
        _reject(lambda: Reduction(Shape(1, 1, 1)).add(first, [value]*16), "overflow")
    _reject(lambda: gzip_member(bytes(129), "stored"), "two 64-byte rows")
    _reject(lambda: Shape(True, 1, 1), "positive")
    _reject(lambda: load_receipt(b'{"x":true,"x":true}'), "duplicate")
    _reject(lambda: load_receipt(b'{"x":NaN}'), "unexpected JSON")


def _aligned_fragments():
    # A complete group costs one eight-byte read, with one extra read per
    # residual size bit. Beat 9 has 33 bytes left at the first source offset.
    def count(size):
        return size//8 + (size % 8).bit_count()

    for n in range(1, 162):
        first = ([9] * (1 + count(min(n-1, 32))) + [10] * count(min(max(n-33, 0), 64))
                 + [11] * count(max(n-97, 0)))
        second = ([9] * count(min(n, 64)) + [10] * count(min(max(n-64, 0), 64))
                  + [11] * count(max(n-128, 0)))
        need(fragments(0x25f, n) == first and fragments(0x240, n) == second,
             f"wrong aligned transaction list for {n} source bytes")
        # Count all transactions on channel one from the known transfer
        # widths. Exercise either operand against a stored 151-byte member.
        first_odd = 1 + count(min(n-1, 32)) + count(max(n-97, 0))
        second_odd = count(min(n, 64)) + count(max(n-128, 0))
        fixed_first = 1 + count(32) + count(151-97)
        fixed_second = count(64) + count(151-128)
        need(_verify_token(first, fragments(0x240, 151)) == 8*((first_odd + fixed_second + 10) % 8)
             and _verify_token(fragments(0x25f, 151), second) == 8*((fixed_first + second_odd + 10) % 8),
             f"wrong result read token for {n} source bytes")
    return 2*161


def _serializer_controls():
    # Five artificial eight-byte fragments. A late admission of slot
    # one reveals a stall on the first fragment. It shifts the earliest
    # edge on which the third fragment can replace the second.
    def check(fourth, fifth, finish=106):
        _serialize([23, 24, 44, fourth, fifth], [39, 53, 67, 82, 96], 20, finish, 40)

    check(64, 73)
    check(65, 73)
    check(66, 74)
    check(65, 73, 111)
    _reject(lambda: check(66, 73), "serializer reused")
    _reject(lambda: check(65, 73, 105), "last byte precedes")
    _reject(lambda: _serialize([23, 24, 45], [39, 53, 67], 20, 100, 24), "delayed first")
    _reject(lambda: _serialize([23, 25, 44], [39, 53, 67], 20, 100, 24), "invalid source admission")
    return dict(allowed=4, rejected=4)


def _cfg_controls():
    # Inert cycle and lane pairs. No model transcript or claimed payment.
    refused = 0
    for first, replies in ((0, [(104, 0), (107, 1)]), (1, [(104, 1), (107, 0)])):
        edges = [(101, 0), (101, 1), *replies]
        _cfg_schedule(edges, first, 100, 119, 11)
        _reject(lambda: _cfg_schedule(edges, 1-first, 100, 119, 11), "wrong CFG payment")
        refused += 1
        for delta in (-1, 1):
            for i, (cycle, lane) in enumerate(edges):
                changed = edges.copy()
                changed[i] = (cycle + delta, lane)
                _reject(lambda: _cfg_schedule(changed, first, 100, 119, 11), "wrong CFG payment")
                refused += 1
            _reject(lambda: _cfg_schedule(edges, first, 100, 119+delta, 11), "wrong CFG payment")
            refused += 1
    return refused


def _source_controls():
    # Small artificial parser inputs only. No model transcript or build receipt.
    prefix = b"DXA_COLD_KPAIR_SECOND_SOURCE_ERROR_REVOKE "
    fields = ("epoch=367038514 prepare_id=506072043 source_tag=163 install_tag=49569 revoke_tag=64668 "
              "read_status=5 cmd_cycle=1001 booked=3 cfg_owed=0 known=3 revoked=3 cleanup_fault=0 "
              "protocol_fault=0 cfg_held0=5 cfg_held1=2 offer_cycle=1009 held=11 paid_cycle=1020 "
              "paid=1 timeout=0 quiet_tail_samples=64").split()

    def parse(tokens):
        event = Events(prefix + " ".join(tokens).encode() + b"\n")
        return _error_revoke(event, dict(paid_cycle=936, quiet_tail_samples=64))

    need(parse(fields) == {key: int(value) for key, value in (item.split("=") for item in fields)},
         "error-side source payment decoded incorrectly")
    for i, item in enumerate(fields):
        key, value = item.split("=")
        changed = fields.copy()
        changed[i] = f"{key}={int(value)+1}"
        _reject(lambda: parse(changed), "SECOND_SOURCE_ERROR_REVOKE."+key)
    return len(fields)


def _resource_metadata():
    # Only the metadata schema is exercised here. No logs, ELF or execution are supplied.
    fields = dict(argv=[], exit_code=None, output_sha256=None)
    check_stage_metadata(fields, "compile-product-rtl", None)
    _reject(lambda: check_stage_metadata(fields | {"timeout_seconds": 900}, "compile-product-rtl", None),
            "unexpected stage fields")
    for profile, seconds in (("strict", 900), ("serial-extended", 1350)):
        for name, limit in (("product-translate", 230), ("compile-product-rtl", seconds), ("link", 180)):
            metadata = dict(**fields, timeout_seconds=limit, elapsed_ns=1, peak_child_kib_so_far=1,
                            disk_free_after=0)
            check_stage_metadata(metadata, name, profile)
            check_stage_metadata(metadata | {"elapsed_ns": limit*10**9}, name, profile)
            for bad in ({"timeout_seconds": limit+1}, {"elapsed_ns": 0}, {"peak_child_kib_so_far": False},
                        {"disk_free_after": -1}, {"elapsed_ns": limit*10**9+1}):
                _reject(lambda: check_stage_metadata(metadata | bad, name, profile), "resource measurements")


def _cli(args, rc, expected):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            status = cli.main(list(map(str, args)))
        except SystemExit as error:
            status = error.code
    text = err.getvalue() if rc else out.getvalue()
    need(status == rc and expected in text and (not rc or not out.getvalue()),
         f"CLI {args!r} returned {status}, stdout={out.getvalue()!r}, stderr={err.getvalue()!r}")


def _admission(directory):
    case = next(smoke())
    data = directory / "inputs with space"
    _cli(["example", "--dir", data, *case.options()], 0, "host-only")
    a, b = data / "A.i8", data / "B.i8"
    need((a.read_bytes(), b.read_bytes()) == (case.a, case.b), "generator changed")
    out = data / "C.i32le"
    out.write_bytes(case.exact())
    verify = ["verify", "--a", a, "--b", b, "--out", out, *case.options()]
    _cli(verify, 0, "host-only")
    for bad in (case.exact()[:-1], case.exact()+b"0"):
        out.write_bytes(bad)
        _cli(verify, 1, "expected exactly")
    marker = b"preserve existing output"
    out.write_bytes(marker)
    report = data / "attempt.json"
    dummy = data / "dxa-cold-kpair-sim"
    link = data / "symlink"
    link.symlink_to(a)
    hard = data / "hardlink"
    hard.hardlink_to(b)
    pipe = data / "pipe"
    os.mkfifo(pipe)
    used_trace = data / "trace"
    used_trace.mkdir()
    sidecar = data / "product-translate.log"
    sidecar.write_bytes(case.a)
    alias = data / "sidecar-link"
    alias.hardlink_to(sidecar)
    symbolic = data / "sidecar-symlink"
    symbolic.symlink_to(sidecar)
    objects = data / "obj"
    objects.mkdir()
    nested = objects / "nested"
    nested.mkdir()
    (nested / "private.o").write_bytes(case.a)
    hidden = data / "object-link"
    hidden.hardlink_to(nested / "private.o")
    options = dict(a=a, b=b, out=out, report=report, model=dummy, m=4, k=16, n=8, seed=246)
    failed = []

    def refusal(message, *, extra=(), rc=1, unsafe=False, **changes):
        args = [x for k, v in (options | changes).items() for x in ("--"+k, v)]
        report.write_bytes(marker)
        _cli([*args, *extra], rc, message)
        if unsafe:
            need(report.read_bytes() == marker, "unsafe report path written")
        else:
            entry = json.loads(report.read_bytes())
            need(entry["outcome"] == "failed" and not entry["partial"] and not entry["runs"]
                 and entry["observed"]["starts"] == 0 and entry["output_sha256"] is None,
                 "bad preflight evidence")
        need(out.read_bytes() == marker, "preflight failure changed C")
        failed.append(message)

    with patch("dxa_gemm.client.run_child", side_effect=AssertionError("unexpected model launch")):
        for dimension in ("m", "k", "n"):
            refusal("positive", **{dimension: 0})
            for invalid in ("-1", "+1", "01", " 1", "1 ", "1e3", "1_0", "０", "", "9"*32):
                refusal("unsigned decimal", **{dimension: invalid})
        refusal("32 bits", m=4294967296)
        refusal("worst-case", k=131072)
        refusal("work exceeds", m=2049)
        refusal("work exceeds", k=8193)
        refusal("differs from the supplied", seed=247)
        refusal("unsigned decimal", seed="00")
        refusal("gzip encoding", encoding="invalid")
        refusal("duplicate", rc=64, unsafe=True, extra=("--m", 4))
        refusal("unrecognized", rc=64, unsafe=True, extra=("--mo", dummy))
        refusal("final name", rc=64, unsafe=True, report=f"{report}/.")
        refusal("final name", rc=64, unsafe=True, out=f"{out}/.")
        refusal("final name", rc=64, unsafe=True, out=used_trace / "..")
        for parent in (data / "absent", out):
            refusal("ambiguous parent", rc=64, unsafe=True, report=parent / ".." / report.name)
        refusal("overlap", out=used_trace / ".." / a.name)
        refusal("overlap", out=a)
        refusal("overlap", out=report, unsafe=True)
        refusal("overlap", report=out, unsafe=True)
        refusal("overlap", report=a, unsafe=True)
        refusal("overlap", report=cli.ARCHIVE, unsafe=True)
        refusal("overlap", report=sidecar, unsafe=True)
        refusal("overlap", out=data / "build-receipt.json")
        refusal("overlap", out=objects / "generated.o")
        refusal("overlap", out=sidecar)
        refusal("unsafe destination", out=alias)
        refusal("unsafe destination", report=alias, unsafe=True)
        refusal("overlap", out=symbolic)
        refusal("overlap", a=symbolic)
        refusal("hard-linked", a=alias)
        refusal("hard-linked", a=hidden)
        refusal("overlap", a=sidecar)
        refusal("overlap", model=a)
        refusal("overlap", out=dummy)
        refusal("overlap", **{"trace-dir": out})
        refusal("overlap", **{"trace-dir": data / "build-failure.json"})
        refusal("overlap", out=link)
        refusal("unsafe destination", out=hard)
        refusal("unsafe destination", out=pipe)
        refusal("regular file", b=pipe)
        refusal("symlink", a=link)
        refusal("File exists", **{"trace-dir": used_trace})
        failure = data / "build-failure.json"
        for create in (failure.touch, lambda: failure.symlink_to(sidecar),
                       lambda: failure.symlink_to("missing"), lambda: os.mkfifo(failure)):
            create()
            refusal("build failure marker")
            failure.unlink()
        failure.mkdir()
        refusal("build failure marker")
        failure.rmdir()
        refusal("build-receipt.json")
        for path in (a, b):
            initial = path.read_bytes()
            for bad in (initial[:-1], initial+b"0"):
                path.write_bytes(bad)
                refusal("expected exactly")
            path.write_bytes(initial)
    need((a.read_bytes(), b.read_bytes()) == (case.a, case.b), "failure changed inputs")
    need(sidecar.read_bytes() == case.a and symbolic.is_symlink() and sidecar.samefile(alias),
         "changed protected model sidecar")
    return failed


def _publication(directory):
    destination = directory / "prior.i32"
    destination.write_bytes(b"keep prior C")
    before = destination.stat()

    def failed_report():
        raise OSError("report unavailable")

    with cli._destination(destination, set()) as publish:
        _reject(lambda: publish(b"replacement", ready=failed_report), "report unavailable", OSError)
    need(destination.read_bytes() == b"keep prior C" and before.st_ino == destination.stat().st_ino,
         "report failure changed committed output")
    failure = directory / "build-failure.json"
    with cli._destination(destination, set(), model_build=directory) as publish:
        _reject(lambda: publish(b"replacement", ready=failure.touch), "build failure marker")
    failure.unlink()
    need(destination.read_bytes() == b"keep prior C" and before.st_ino == destination.stat().st_ino,
         "late build failure changed committed output")
    with cli._destination(destination, set()) as publish:
        destination.write_bytes(b"concurrent update")
        _reject(lambda: publish(b"replacement"), "destination changed")
    need(destination.read_bytes() == b"concurrent update", "overwrote a concurrent writer")
    for closed in (False, True):
        read, write = os.pipe()
        if closed:
            os.close(read)
        with os.fdopen(write, "w") as stream, redirect_stdout(stream):
            cli._notice("complete")
        if not closed:
            with os.fdopen(read, "rb") as stream:
                need(stream.read() == b"complete\n", "missing publication notice")


def _supervise(directory):
    records = []

    def check(code, status, reason=None, timeout=5, pid=False):
        with open(sys.executable, "rb") as exe:
            result = run_child([sys.executable, "-I", "-S", "-B", "-c", code], directory, exe.fileno(), timeout)
        need((result.exit_code, result.failure) == (status, reason), f"wrong child outcome: {result!r}")
        if pid:
            child = int(result.stdout.strip())
            need(not Path(f"/proc/{child}").exists(), f"child pid {child} survived")
        records.append(dict(exit_code=result.exit_code, failure=result.failure, elapsed_ns=result.elapsed_ns))

    check("print('ok')", 0)
    check("import sys; sys.exit(7)", 7)
    check("import os,signal; os.kill(os.getpid(),signal.SIGTERM)", -signal.SIGTERM)
    check("import time; print('x'*201,flush=True); time.sleep(30)",
          -signal.SIGTERM, "model stdout limit exceeded")
    check("import sys,time; print('x'*65536,file=sys.stderr); time.sleep(30)",
          -signal.SIGTERM, "model stderr limit exceeded")
    check(f"import os,signal,time\nif os.getppid()=={os.getpid()}: os.kill({os.getpid()}, signal.SIGTERM)\ntime.sleep(30)",
          -signal.SIGTERM, f"interrupted by signal {signal.SIGTERM.value}")
    fork = "import os,time\nif os.fork():\n    time.sleep(30)\nprint(os.getpid(), flush=True)\n"
    check(fork + "time.sleep(30)", -signal.SIGTERM, "model timeout", timeout=1, pid=True)
    check(fork + "os.setsid(); time.sleep(30)", -signal.SIGTERM, "model timeout", timeout=1, pid=True)
    check("import os,signal,time\nsignal.signal(signal.SIGTERM,signal.SIG_IGN)\n"
          "if os.fork(): time.sleep(30)\nos.setsid()\nif os.fork(): time.sleep(30)\n"
          "print(os.getpid(), flush=True); time.sleep(30)",
          -signal.SIGKILL, "model timeout", timeout=1, pid=True)
    check("import os,time\nif os.fork(): os._exit(0)\n"
          "os.setsid(); print(os.getpid(), flush=True); os.close(1); os.close(2); time.sleep(30)",
          0, "model left child processes running", pid=True)
    with subprocess.Popen([sys.executable, "-I", "-S", "-B", "-c", "import time; time.sleep(30)"]) as other:
        try:
            _reject(lambda: check("print('unreachable')", 0), "exclusive child ownership", RuntimeError)
            need(other.poll() is None, "killed an unrelated process")
            records.append(dict(refusal="exclusive child ownership", unrelated_live=True))
        finally:
            other.terminate()
    previous = signal.signal(signal.SIGCHLD, signal.SIG_IGN)
    try:
        _reject(lambda: check("import sys; sys.exit(7)", 7), "default SIGCHLD disposition", RuntimeError)
        records.append(dict(refusal="ignored SIGCHLD"))
    finally:
        signal.signal(signal.SIGCHLD, previous)
    return records


def test_host(output, evidence):
    cases = [*smoke(), *directed(), *random_cases(128),
             Case("limit-k", 1, 8192, 1, b"\x80"*8192, b"\x80"*8192)]
    # Eight bounded outer products cover every signed byte pair, including -128 squared.
    cases.extend(Case(f"outer-{i:03d}", 32, 1, 256, bytes(range(i, i+32)), bytes(range(256)))
                 for i in range(0, 256, 32))
    evidence["differential"] = [_case(case) for case in cases]
    evidence["zero_suffix_lengths"] = _tails()
    _accounting()
    need(sum(c["smaller_fixed_blocks"] for c in evidence["differential"]) > 0,
         "no actual compression exercised")
    evidence["mutations"] = _framing() | _secded()
    _reduction()
    _resource_metadata()
    evidence["invalid_revoke_fields"] = _source_controls()
    evidence["invalid_cfg_schedules"] = _cfg_controls()
    evidence["checked_fragment_lists"] = _aligned_fragments()
    evidence["serializer_controls"] = _serializer_controls()
    with tempfile.TemporaryDirectory(dir=output) as temporary:
        scratch = Path(temporary)
        evidence["admission_refusals"] = _admission(scratch)
        _publication(scratch)
        evidence["publication_controls"] = ["failed report", "intervening output change",
                                            "normal notice", "closed stdout"]
        evidence["transport"] = _supervise(scratch)
    print(f"host-only: {len(cases)} differential cases, {sum(evidence['mutations'].values())} "
          f"mutations, {len(evidence['admission_refusals'])} preflight refusals, zero model starts")

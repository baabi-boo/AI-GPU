# SPDX-License-Identifier: Apache-2.0
"""Exercise the packaged client and replay actual model transfers independently."""

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
import gzip
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

from dxa_int8_cases import (ANCHORS, Case, check_packed, check_request, check_slot, compare_dense,
                            directed, need, random_cases, sha, smoke)
from dxa_gemm import cli
from dxa_gemm.client import verified_write_digest
from dxa_gemm.model import CONTRACT, open_model, read_bytes
from dxa_gemm.monitor import check_events
from dxa_gemm.reference import Mismatch
from dxa_gemm.tiles import Shape
from dxa_gemm.transport import run_child

PRIOR_OUTPUT = b"prior output must survive in full"
IDENTITIES = ((1, 114, 0, 155, 135, 0, 0, 367038513, 0, 768, 64, 0),
              (2, 36, 181, 98, 85, 136, 0, 367038514, 506072043, 832, 64, 0))


def _fields(raw):
    records = {}
    for line in raw.decode("ascii").splitlines():
        label, *tokens = line.split(" ")
        fields = dict(token.split("=", 1) for token in tokens)
        name = label.removeprefix("DXA_COLD_KPAIR_")
        need(label != name and name not in records and len(fields) == len(tokens), "ambiguous diagnostics")
        records[name] = fields
    return records


def _in_process(argv, intercept):
    out, err = io.StringIO(), io.StringIO()
    with patch("dxa_gemm.client.run_child", new=intercept), redirect_stdout(out), redirect_stderr(err):
        code = cli.main(argv[1:])
    return code, out.getvalue().encode(), err.getvalue().encode()


def _exercise_error(argv, ordinal):
    """Change one model argument only. The real ELF must return the failing status and streams."""
    starts = 0

    def inject(command, cwd, fd, timeout):
        nonlocal starts
        starts += 1
        if starts == ordinal:
            command = [*command[:-1], "--fail-second-result-read", command[-1]]
        return run_child(command, cwd, fd, timeout)

    return _in_process(argv, inject)


def _public_command(argv):
    env = {"LC_ALL": "C", "PATH": str(Path(sys.executable).parent) + os.pathsep + os.defpath}
    with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=env) as process:
        try:
            out, err = process.communicate(timeout=650)
        except BaseException:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
            raise
    return process.returncode, out, err


def _inspect_pair(case, positions, root, run, pair, failed, model, identities):
    label = f"{case.name}/{pair}"
    directory = root / f"pair-{pair:04d}"
    frame = (directory / "stdout.bin").read_bytes()
    log = (directory / "stderr.log").read_bytes()
    need(run["stdout_sha256"] == sha(frame) and run["stderr_sha256"] == sha(log)
         and run["stdout_bytes"] == len(frame) and run["stderr_bytes"] == len(log), label+" raw hashes")
    expected = [str(model.path), "--framed-results", "--codec", "gzip", "--second-gzip-input",
                "second.gz", *model.profile.options(), "--audit-second-host-pins",
                "--audit-second-verify-pins", "--audit-second-write-pins"]
    if failed:
        expected.append("--fail-second-result-read")
    need(run["argv"] == expected + ["first.gz"] and run["pair"] == pair
         and len(run["run_id"]) == 32 and run["run_id"] not in identities, label+" launch identity")
    identities.add(run["run_id"])
    actual = _fields(log)
    reported = {name: {k: str(v) for k, v in fields.items()} for name, fields in run["events"].items()}
    need(actual == reported, label+" typed records differ from raw stderr")
    summary = actual["SIM"]
    need(summary["undrained"] == "0" and summary["media_idle"] == "1" and summary["timed_out"] == "0"
         and actual["PAYLOAD"]["paid"] == "1" and actual["PAYLOAD"]["held"] == "11", label+" debt")
    if failed:
        read = actual["SECOND_RESULT_VERIFY"]
        need(frame == b"" and run["exit_code"] == 2 and summary["outcome"] == "device_failure"
             and read["paid"] == "1" and read["read_status"] == "5" and read["verified_bytes"] == "0"
             and read["cfg_revoke_paid"] == "1" and actual["SECOND_HOST"]["paid"] == "0"
             and actual["SECOND_RESULT_WRITE_CLOSE"]["paid"] == "0", label+" uncontained failure")
        if model.profile.windows:
            source = actual["SECOND_SOURCE"]
            need(source["raw_installed"] == "3" and source["raw_revoked"] == ("3" if model.profile.error_revoke else "0")
                 and source["closed"] == source["close_paid"] == source["ack"] == "0"
                 and actual["SECOND_TMEM_LEASE_RETIRE"]["reuse"] == "0", label+" release after failure")
        if model.profile.failure:
            failure = actual["SECOND_READ_FAILURE"]
            need(failure["paid"] == failure["reset_required"] == failure["ownership_known"] == "1"
                 and failure["installed"] == "3" and failure["revoked"] == "0"
                 and failure["host_visible"] == failure["reuse"] == "0", label+" missing terminal")
        if model.profile.error_revoke:
            close = actual["SECOND_SOURCE_ERROR_REVOKE"]
            need(close["paid"] == "1" and close["known"] == close["revoked"] == "3"
                 and close["read_status"] == "5" and close["cleanup_fault"] == close["protocol_fault"] == "0"
                 and int(close["cmd_cycle"]) == int(actual["SECOND_READ_FAILURE"]["paid_cycle"]) + 65
                 and int(summary["cycles"]) == int(close["paid_cycle"]) + 64, label+" source revocation")
    else:
        need(run["exit_code"] == 0 and summary["outcome"] == "complete" and len(frame) == 200
             and struct.unpack_from("<8sHHI", frame) == (b"DXARSLT1", 1, 2, 92), label+" frame")
        if case.name in ANCHORS:
            need((summary["phy_reads"], summary["phy_writes"], summary["phy_paid"]) == ("50", "8", "58"),
                 label+" ordinary modeled PHY count")
            if not model.profile.retire:
                need(summary["cycles"] == "1835", label+" P244 cycle drift")
    need(len(run["slots"]) == 2, label+" manifest size")
    total = useful = useful_ops = 0
    for i, slot in enumerate(run["slots"]):
        origin = positions[2*(pair-1)+i]
        raw = (directory / ("second.gz" if i else "first.gz")).read_bytes()
        image = gzip.decompress(raw)
        offset = 16 + 92*i
        raw_result = None if failed else frame[offset+28:offset+92]
        need(len(raw) <= 161 and len(image) == 128, label+" manifest input")
        check_slot(case, origin, slot, IDENTITIES[i], image, raw, raw_result)
        if case.name == "fixed-repeat":
            need(len(raw) < 151 and raw[10] & 7 == 3, label+" missing fixed compression")
        total += len(raw)
        want = check_packed(case, origin, image)
        if failed:
            need("payload_sha256" not in slot, label+" failed transfer counted as a payload")
            if i == 1:
                row = bytes.fromhex(actual["SECOND_WRITEBACK"]["tile"])
                need(struct.unpack("<16i", row) == want and sha(row) == run.get("audited_write_sha256"),
                     label+" wrong prior paid write on failed read")
        else:
            need(struct.unpack_from("<6BHIIQHH", frame, offset) == IDENTITIES[i], label+" wire identity")
            need(struct.unpack("<16i", raw_result) == want, label+f" bad signed payload slot {i+1}")
            if origin:
                row, col, depth = origin
                useful += 1
                useful_ops += 2 * min(case.m-row, 4) * min(case.n-col, 4) * min(case.k-depth, 16)
    return total, useful, useful_ops


def _request(args, case, model, directory):
    directory.mkdir()
    a, b = directory / "A.i8", directory / "B.i8"
    a.write_bytes(case.a)
    b.write_bytes(case.b)
    out = directory / "C.i32le"
    out.write_bytes(PRIOR_OUTPUT)
    before = out.stat()
    trace = directory / "trace"
    receipt = directory / "report.json"
    argv = list(map(str, [args.tool, "--model", model.path, *case.options(), "--encoding", case.encoding,
                          "--a", a, "--b", b, "--out", out, "--trace-dir", trace, "--report", receipt]))
    return argv, out, before, trace, receipt


def _workload(args, evidence, case, model, identities, inject=None):
    name = case.name if inject is None else f"{case.name}-read-failure-{inject}"
    directory = args.out / name
    argv, out, before, trace, receipt = _request(args, case, model, directory)
    started = time.monotonic_ns()
    code, stdout, stderr = _exercise_error(argv, inject) if inject else _public_command(argv)
    call_ns = time.monotonic_ns() - started
    (directory / "client.out").write_bytes(stdout)
    (directory / "client.err").write_bytes(stderr)
    need(receipt.is_file(), f"{name}: client exit {code} without report, stderr {stderr[-1024:]!r}")
    encoded_report = receipt.read_bytes()
    report = json.loads(encoded_report)
    observed = report["observed"]
    evidence["model_starts"] += observed["starts"]
    check_request(case, argv, report, call_ns)
    need(code == (2 if inject else 0) and report["outcome"] == ("device_failure" if inject else "complete"),
         f"{name}: unexpected client exit {code}, stderr {stderr[-1024:]!r}")
    need(report["tool"]["sha256"] == evidence["tool_sha256"] and report["model"] == model.identity
         and report["first_mismatch"] is None, f"{name}: wrong tool, model or result")
    positions = case.positions()
    count = len(positions)
    pairs = (count+1)//2
    if count % 2:
        positions.append(None)
    starts = inject or pairs
    complete = starts - bool(inject)
    need(observed["starts"] == observed["confirmed_resets"] == len(report["runs"]) == starts
         and observed["complete_pairs"] == complete and observed["read_errors"] == int(bool(inject))
         and observed["corrections"] == 0 and len(list(trace.iterdir())) == starts, name+" starts")
    planned = report["plan"]
    ops = 2*case.m*case.n*case.k
    need(planned["useful_tiles"] == count and planned["pairs"] == pairs and planned["useful_ops"] == ops
         and planned["padding_ops"] == 1024*pairs - ops, name+" planned work")
    submitted = useful = used_ops = 0
    for pair, run in enumerate(report["runs"], 1):
        size, tiles, operations = _inspect_pair(case, positions, trace, run, pair, pair == inject, model, identities)
        submitted += size
        useful += tiles
        used_ops += operations
    need(observed["submitted_bytes"] == submitted and observed["decoded_bytes"] == 256*starts
         and observed["checked_tiles"] == useful and observed["checked_padding_tiles"] == 2*complete-useful
         and observed["useful_ops"] == used_ops and observed["padding_ops"] == 1024*complete-used_ops,
         name+" accepted work")
    for key in ("cycles", "phy_reads", "phy_writes", "phy_paid"):
        need(observed[key] == sum(r["events"]["SIM"][key] for r in report["runs"]), name+" total "+key)
    if inject:
        need(not stdout and b"status 5" in stderr and report["partial"] is True and report["output_sha256"] is None
             and before.st_ino == out.stat().st_ino and before.st_ctime_ns == out.stat().st_ctime_ns
             and out.read_bytes() == PRIOR_OUTPUT, name+" published partial result")
    else:
        output = out.read_bytes()
        need(not stderr and report["partial"] is False and sha(output) == report["output_sha256"],
             name+" public output")
        compare_dense(case, output)
    evidence["workloads"].append(dict(name=name, shape=case.dims, seed=case.seed, expected_exit=code,
                                      encoding=case.encoding, injection_pair=inject,
                                      output_sha256=report["output_sha256"], report_sha256=sha(encoded_report),
                                      call_wall_ns=call_ns, elapsed_host_ns=report["elapsed_host_ns"],
                                      observed=observed))
    print(f"{name} exit={code} starts={starts} cycles={observed['cycles']} sha256={report['output_sha256']}",
          flush=True)
    return trace


def _host_column_swap(args, evidence, case, model, identities):
    """After a genuine payment, perturb only the host copy consumed by the client."""
    directory = args.out / "host-column-swap"
    argv, out, before, trace, receipt = _request(args, case, model, directory)
    positions = case.positions()
    starts = 0
    mutation = dict(scope="host copy after successful native payment")

    def perturb(command, cwd, fd, timeout):
        nonlocal starts
        child = run_child(command, cwd, fd, timeout)
        starts += 1
        if starts != 2:
            return child
        (cwd / "native-stdout.bin").write_bytes(child.stdout)
        (cwd / "native-stderr.log").write_bytes(child.stderr)
        frame = child.stdout
        need(not child.failure and child.exit_code == 0 and len(frame) == 200
             and struct.unpack_from("<8sHHI", frame) == (b"DXARSLT1", 1, 2, 92), "missing real payment")
        members = tuple((cwd / (name + ".gz")).read_bytes() for name in ("first", "second"))
        images = tuple(gzip.decompress(m) for m in members)
        events = check_events(child.stderr, model.profile, members, images[1], frame[136:], False)
        for slot, identity in enumerate(IDENTITIES):
            offset = 16 + 92*slot
            need(struct.unpack_from("<6BHIIQHH", frame, offset) == identity and
                 struct.unpack_from("<16i", frame, offset+28) == check_packed(case, positions[2+slot], images[slot]),
                 "incorrect native result before host perturbation")
        values = list(struct.unpack_from("<16i", frame, 44))
        expected = values[0]
        for row in range(0, 16, 4):
            values[row], values[row+1] = values[row+1], values[row]
        modified = frame[:44] + struct.pack("<16i", *values) + frame[108:]
        need(expected != values[0] and sum(values) == sum(struct.unpack_from("<16i", frame, 44)),
             "ineffective host perturbation")
        mutation.update(native_exit=child.exit_code, native_stdout_sha256=sha(frame),
                        native_stderr_sha256=sha(child.stderr), native_sim=events["SIM"],
                        changed_stdout_sha256=sha(modified), expected=expected, observed=values[0])
        return replace(child, stdout=modified)

    code, stdout, stderr = _in_process(argv, perturb)
    evidence["model_starts"] += starts
    (directory / "client.out").write_bytes(stdout)
    (directory / "client.err").write_bytes(stderr)
    report = json.loads(receipt.read_bytes())
    need(code == 1 and not stdout and starts == len(report["runs"]) == 2
         and report["outcome"] == "failed" and report["partial"] is True
         and report["observed"]["complete_pairs"] == 1 and report["output_sha256"] is None,
         f"host swap escaped or client continued, exit={code} starts={starts}")
    _inspect_pair(case, positions, trace, report["runs"][0], 1, False, model, identities)
    run = report["runs"][1]
    need(run["outcome"] == "tile_mismatch" and run["exit_code"] == 0
         and run["stdout_sha256"] == mutation["changed_stdout_sha256"]
         and run["stderr_sha256"] == mutation["native_stderr_sha256"]
         and run["run_id"] not in identities, "unattributed host mutation")
    identities.add(run["run_id"])
    detail = report["first_mismatch"]
    row, col, depth = positions[2]
    replay = [(trace / "pair-0002" / (name + ".gz")).read_bytes() for name in ("first", "second")]
    need(detail == dict(seed=case.seed, pair=2, slot=1, row=row, column=col, depth=[depth, depth+16],
                        expected=mutation["expected"], observed=mutation["observed"], argv=run["argv"],
                        packed_hex=gzip.decompress(replay[0]).hex(), gzip_pair_hex=[m.hex() for m in replay]),
         "incorrect first mismatch or unreplayable inputs")
    need(before.st_ino == out.stat().st_ino and before.st_ctime_ns == out.stat().st_ctime_ns
         and out.read_bytes() == PRIOR_OUTPUT, "host mutation replaced prior C")
    mutation.update(client_exit=code, model_starts=starts, report_sha256=sha(receipt.read_bytes()))
    evidence["host_perturbation"] = mutation


def _direct_events(name, actual, audited):
    shared = {"PAYLOAD", "IMPORT", "LEASE_CLOSE", "SOURCE_CLOSE", "BOOT_REARM", "SECOND_LEASE"}
    pins = {"SECOND_RESULT_WRITE_PHY", "SECOND_VERIFY_INSTALL", "SECOND_VERIFY_REVOKE",
            "SECOND_VERIFY_PHY", "SECOND_HOST_DATA"}
    need(all(actual.get(key) == audited[key] for key in shared),
         name+" first payment or second setup changed")
    sim = actual["SIM"]
    need(sim["media_idle"] == "1" and sim["undrained"] == sim["timed_out"] == "0"
         and actual["PAYLOAD"]["paid"] == "1", name+" terminal")
    if name == "binary":
        need(actual.keys() == shared | {"SIM"} and sim["outcome"] == "complete"
             and sim["verified_bytes"] == "64" and sim["write_closed"] == "1"
             and actual["BOOT_REARM"]["paid"] == actual["SECOND_LEASE"]["live"] == "1",
             "legacy binary mode changed its lifecycle")
    elif name == "compact":
        need(sim["outcome"] == "complete" and "SECOND_HOST" in actual
             and actual == {k: v for k, v in audited.items() if k not in pins},
             "compact payment differs from the audited replay")
    elif name == "late-host":
        host = actual["SECOND_HOST"]
        need(sim["outcome"] == "protocol_fault" and host["held"] == "11"
             and host["probe"] == host["paid"] == host["fault_retired"] == "1", name+" revocation")
    else:
        source = actual["SECOND_IMPORT"]
        need(name == "bad-crc" and sim["outcome"] == "device_failure"
             and source["status"] == source["paid"] == "1" and source["tmem_paid"] == source["write_mask"] == "0"
             and actual["SECOND_HOST"]["paid"] == "0" and "SECOND_READ_FAILURE" not in actual
             and "SECOND_SOURCE_ERROR_REVOKE" not in actual,
             name+" CRC containment")


def _direct(args, evidence, model, first):
    reference = (first / "stdout.bin").read_bytes()
    audited = _fields((first / "stderr.log").read_bytes())
    options = ["--framed-results", "--codec", "gzip", "--second-gzip-input", "second.gz", *model.profile.options()]
    controls = [("compact", options, 0, reference),
                ("binary", ["--binary-result", "--codec", "gzip"], 0, reference[44:108]),
                ("bad-crc", options, 2, b"")]
    if not model.profile.windows:
        controls.append(("late-host", [*options, "--second-host-held-fault-control"], 1, b""))
    for name, flags, status, expected in controls:
        path = args.out / name
        path.mkdir()
        (path / "first.gz").write_bytes((first / "first.gz").read_bytes())
        member = bytearray((first / "second.gz").read_bytes())
        if name == "bad-crc":
            member[-8] ^= 1
        if name != "binary":
            (path / "second.gz").write_bytes(member)
        child = run_child([str(model.path), *flags, "first.gz"], path, model.fd, 90)
        evidence["model_starts"] += 1
        (path / "stdout.bin").write_bytes(child.stdout)
        (path / "stderr.log").write_bytes(child.stderr)
        need(child.exit_code == status and child.stdout == expected and not child.failure,
             f"{name}: unexpected direct run ({child.exit_code}, {child.failure}, {len(child.stdout)} bytes)")
        events = _fields(child.stderr)
        _direct_events(name, events, audited)
        evidence["direct"].append(dict(name=name, argv=child.argv, exit_code=child.exit_code,
                                       stdout_bytes=len(child.stdout), stdout_sha256=sha(child.stdout),
                                       stderr_sha256=sha(child.stderr), elapsed_ns=child.elapsed_ns,
                                       sim=events["SIM"], records=sorted(events)))


def _mutations(path, profile, failed):
    raw = (path / "stderr.log").read_bytes()
    members = tuple((path / (s+".gz")).read_bytes() for s in ("first", "second"))
    image = gzip.decompress(members[1])
    payload = None if failed else (path / "stdout.bin").read_bytes()[136:]

    def reject(data, reason):
        try:
            check_events(data, profile, members, image, payload, failed)
        except ValueError as error:
            need(reason in str(error), f"wrong rejection {error!r} when testing {reason}")
            return
        raise AssertionError(f"accepted false {reason} event")

    records = _fields(raw)
    check_events(raw, profile, members, image, payload, failed)
    reject(raw + raw.splitlines(keepends=True)[0], "duplicate event")
    reject(raw.split(b"\n", 1)[1], "missing event")
    fields = ["SIM.undrained", "SIM.media_idle", "PAYLOAD.paid", "PAYLOAD.held", "SECOND_IMPORT.write_mask",
              "LEASE_CLOSE.boundary_live", "SOURCE_CLOSE.early_departure", "SECOND_READBACK.rows",
              "SECOND_HOST.paid", "SECOND_HOST.held", "SECOND_RESULT_VERIFY.read_status",
              "SECOND_VERIFY_REVOKE.paid", "SECOND_WRITE_CLOSE_REVOKE.paid", "SECOND_RESULT_WRITE_CLOSE.paid"]
    if profile.retire:
        fields.extend(("SECOND_TMEM_LEASE_RETIRE.paid", "SECOND_TMEM_LEASE_RETIRE.reuse"))
    if profile.windows:
        fields.extend(("SECOND_SOURCE.raw_revoked", "SECOND_SOURCE_FEED.hex", "SECOND_SOURCE_PHY.source_paid"))
    if failed and profile.failure:
        fields.extend(("SECOND_READ_FAILURE.paid", "SECOND_READ_FAILURE.reset_required",
                       "SECOND_READ_FAILURE.quiet_tail_samples", "SECOND_READ_FAILURE.ownership_known",
                       "SECOND_READ_FAILURE.revoked"))
    if failed and profile.error_revoke:
        fields.extend("SECOND_SOURCE_ERROR_REVOKE." + key for key in records["SECOND_SOURCE_ERROR_REVOKE"])
    for field in fields:
        name, key = field.split(".")
        old = records[name][key]
        new = "1" if old == "0" else "0"
        prefix = "DXA_COLD_KPAIR_"+name+" "
        lines = raw.decode("ascii").splitlines(keepends=True)
        changed = "".join(line.replace(f" {key}={old}", f" {key}={new}") if line.startswith(prefix)
                          else line for line in lines)
        reject(changed.encode("ascii"), field)

    def changed_stream(stream, event, **updates):
        def line(row):
            return ("DXA_COLD_KPAIR_" + event + " " + " ".join(f"{k}={v}" for k, v in row.items()) + "\n").encode()

        original = records[event]
        before, after = line(original), line(original | updates)
        need(before != after and stream.count(before) == 1, f"ambiguous {event} mutation")
        return stream.replace(before, after, 1)

    def challenge(event, reason, control=None, *, stream=raw, **updates):
        reject(changed_stream(stream, event, **updates), reason)
        fields.append(control or reason)

    challenge("SIM", "model cycles outside", cycles=1)
    phy = "SECOND_VERIFY_PHY"
    token = int(records[phy]["token"])
    challenge(phy, "unmatched second PHY", return_token=token ^ 1)
    # A matching issue/return pair can still refer to the wrong transaction.
    for mask, label in ((1, "wrong PHY slot"), (8, "stale PHY generation")):
        challenge(phy, "unexpected second PHY token", label,
                  token=token ^ mask, return_token=token ^ mask)
    if not failed:
        challenge("SECOND_RESULT_WRITE_CLOSE", "maintenance count", maintenance=2*int(records["SIM"]["cycles"])+1)
        challenge("SECOND_RESULT_WRITE_CLOSE", "unsigned decimal", maintenance=2**64)
    if profile.windows:
        def rows(event):
            return [list(map(int, item.split(":"))) for item in records[event]["trace"].split(",")]

        def encode(entries):
            return ",".join(":".join(map(str, row)) for row in entries)

        cfg = rows("SECOND_SOURCE_CFG")
        for entry in cfg:
            if entry[1] == 0:
                entry[3] ^= 128  # Same low-seven class, disable derivation and matching payments.
        challenge("SECOND_SOURCE_CFG", "outside runner sequence", trace=encode(cfg))
        cfg = rows("SECOND_SOURCE_CFG")
        for entry in cfg:
            entry[3] ^= 3  # Offer 0xa2, 0xc2 with matching revokes and responses.
        challenge("SECOND_SOURCE_CFG", "outside runner sequence", "skipped CFG candidate", trace=encode(cfg))
        for offset in range(2, len(cfg), 4):
            phase = "install" if offset == 2 else "disable"
            cfg = rows("SECOND_SOURCE_CFG")
            first, second = cfg[offset:offset+2]
            first[1:], second[1:] = second[1:], first[1:]  # Preserve both timestamps.
            challenge("SECOND_SOURCE_CFG", "wrong CFG payment", phase+" reversed", trace=encode(cfg))
            cfg = rows("SECOND_SOURCE_CFG")
            cfg[offset][0] += 1
            challenge("SECOND_SOURCE_CFG", "wrong CFG payment", phase+" delayed", trace=encode(cfg))
        if not failed:
            challenge("SECOND_SOURCE", "source close", "early acknowledgement",
                      ack=int(records["SECOND_SOURCE"]["ack"])-1)
            challenge("SIM", "source close", "stretched quiet tail", cycles=int(records["SIM"]["cycles"])+1)
        if failed and profile.error_revoke:
            cfg = rows("SECOND_SOURCE_CFG")
            challenge("SECOND_SOURCE_CFG", "SECOND_SOURCE_CFG.count", "missing disable payment",
                      count=7, trace=encode(cfg[:-1]))
            cfg[-1][3] ^= 128
            challenge("SECOND_SOURCE_CFG", "unpaid source disable", "disable tag alias", trace=encode(cfg))
            challenge("SIM", "read failure did not end", "truncated error tail",
                      cycles=int(records["SIM"]["cycles"])-1)
        source, feed = records["SECOND_SOURCE"], records["SECOND_SOURCE_FEED"]
        challenge("SECOND_SOURCE", "invalid source admission", "unsettled install",
                  consume=int(source["install_paid"])+1)
        challenge("SECOND_SOURCE_FEED", "invalid source admission", "early source terminal",
                  terminal_cycle=int(feed["last_cycle"])+1)
        challenge("SECOND_SOURCE", "invalid source admission", "early CFG handoff",
                  handoff=int(feed["terminal_cycle"])+1)
        if not failed:
            verify = int(records["SECOND_TMEM_STOCK"]["second_host_cycle"]) - 29
        elif profile.failure:
            verify = int(records["SECOND_READ_FAILURE"]["verify_cycle"])
        else:
            verify = int(records["SIM"]["cycles"])
        challenge("SECOND_SOURCE", "verification payment before", "short verification",
                  handoff=verify-34)
        # Move the terminal and handoff together, leaving result transfers
        # and any optional error-side transactions intact.
        later = changed_stream(raw, "SECOND_SOURCE_FEED", terminal_cycle=verify-115)
        challenge("SECOND_SOURCE", "verification payment before", "short result path",
                  stream=later, handoff=verify-113)
        name = "SECOND_SOURCE_GUARD"
        guard = rows(name)
        # The first two stock requests occupy different slots, but share
        # one admission port. Preserve both debts and both full tags.
        need([r[1:3] for r in guard[:2]] == [[0, 0], [1, 0]], "unexpected initial Guard traffic")
        guard[1][0] = guard[0][0]
        challenge(name, "multiple requests admitted", trace=encode(guard))
        guard = rows(name)
        guard[0][0] = int(records["SECOND_SOURCE"]["consume"]) + 2
        challenge(name, "early source slot allocation", trace=encode(guard))
        guard = rows(name)
        guard[-1][0] = int(records["SECOND_SOURCE_FEED"]["last_cycle"])
        challenge(name, "last byte precedes", trace=encode(guard))
        guard = rows(name)
        replies = [r for r in guard if r[2] == 1]
        need([r[1] for r in replies[:2]] == [0, 1] and guard[0][4] == guard[1][4],
             "unexpected initial stock Guard payments")
        first_paid = replies[0][0]
        replies[0][0] = guard[0][0]+3
        challenge(name, "payment before response selection", trace=encode(sorted(guard)))
        replies[0][0] = guard[0][0]+15
        challenge(name, "payment before response selection", "short Guard read", trace=encode(sorted(guard)))
        replies[0][0] = first_paid
        replies[1][0] = first_paid+13
        challenge(name, "too close on the same beat", trace=encode(sorted(guard)))
        replies[1][0] = first_paid
        challenge(name, "simultaneous stock", trace=encode(sorted(guard)))
        replies[1][0] = first_paid-1
        challenge(name, "reordered source Guard", trace=encode(sorted(guard)))
        guard = rows(name)
        requests = [r for r in guard if r[2] == 0]
        paid = {r[3]: r[0] for r in guard if r[2]}
        # Make two inferred loads seven edges apart after an eight-byte
        # fragment, preserving order, identities and the individual read
        # latencies' lower bound. Some short inputs have no such pair.
        for i in range(3, len(requests)-1):
            if 8*(i-1) > int(feed["bytes"]):
                break
            at = requests[i+1][0] - 7
            if requests[i][0] < at <= paid[requests[i][3]] - 16:
                requests[i][0] = at
                challenge(name, "serializer reused", "overlapping source loads", trace=encode(sorted(guard)))
                break
        guard = rows(name)
        requests = [r for r in guard if r[2] == 0]
        across = next(((a, b) for a, b in zip(requests, requests[1:]) if a[4] != b[4]), None)
        if across:
            # Delay the last request on one beat until just after the
            # next beat's request. Keep full tags and a legal read delay.
            before, after = across
            reply, = (r for r in guard if r[2] and r[3] == before[3])
            before[0] = after[0]+1
            reply[0] = before[0]+16
            challenge(name, "out-of-order source admission", trace=encode(sorted(guard)))
        guard = rows(name)
        even = [r for r in guard if r[1] == 0]
        even[2][0] = even[1][0]  # Same edge as the preceding lane-zero response.
        challenge(name, "duplicate lane edge", trace=encode(sorted(guard)))
        guard = rows(name)
        takes = [r for r in guard if r[1:3] == [0, 0]]
        if takes[0][4] != takes[-1][4]:
            takes[0][4], takes[-1][4] = takes[-1][4], takes[0][4]
            challenge(name, "incorrect lane beats", trace=encode(guard))
        guard = rows(name)
        old = takes[-1][3]
        mask = int(records[name]["current0"], 16)
        for entry in guard:
            if entry[3] == old:
                entry[3] += 2
        mask ^= (1 << old) | (1 << (old+2))
        challenge(name, "unexpected source Guard tag", trace=encode(guard), current0=f"{mask:064x}")
        challenge(name, "wrong retired Guard tags", retired1="0"*64)
    return ["duplicate", "omission", *fields]


def _stale_failed_write(first, failed, case, pair, profile):
    """Replace a complete paid write audit with a different real one in memory."""
    prior = (first / "stderr.log").read_bytes()
    raw = (failed / "stderr.log").read_bytes()
    members = tuple((failed / name).read_bytes() for name in ("first.gz", "second.gz"))
    image = gzip.decompress(members[1])
    shape = Shape(*case.dims)
    index = 2*pair - 1
    tile = list(shape.plan())[index]
    origin = case.positions()[index]
    expected = check_packed(case, origin, image)
    good = check_events(raw, profile, members, image, None, True)
    need(verified_write_digest(shape, case.a, case.b, tile, good) == sha(struct.pack("<16i", *expected)),
         "failed read did not preserve the actual preceding write")
    changed = raw
    for name in ("SECOND_WRITEBACK", "SECOND_RESULT_READBACK", "SECOND_RESULT_WRITE_PHY"):
        prefix = ("DXA_COLD_KPAIR_" + name + " ").encode()
        old, = (line for line in raw.splitlines() if line.startswith(prefix))
        other, = (line for line in prior.splitlines() if line.startswith(prefix))
        need(old != other, "stale row control did not change "+name)
        changed = changed.replace(old, other)
    # Transport and ECC still agree. Only comparison to the original operands
    # can show that these transaction records concern another job.
    stale = check_events(changed, profile, members, image, None, True)
    observed = struct.unpack("<16i", bytes.fromhex(stale["SECOND_WRITEBACK"]["tile"]))
    i = next(i for i in range(16) if expected[i] != observed[i])
    try:
        verified_write_digest(shape, case.a, case.b, tile, stale)
    except Mismatch as error:
        need(error.detail["expected"] == expected[i] and error.detail["observed"] == observed[i]
             and error.detail["row"] == origin[0] + i//4 and error.detail["column"] == origin[1] + i%4,
             "stale write rejected at the wrong cell")
        return dict(scope="host mutation of a retained failed-read audit", model_starts=0,
                    pair=pair, native_sha256=sha(raw), changed_sha256=sha(changed), mismatch=error.detail)
    raise AssertionError("accepted a different paid write on a failed read")


def _receipt_controls(workspace, model):
    """Tamper only with private copies. None of these ELF files is executed."""
    rejections = []
    with tempfile.TemporaryDirectory(dir=workspace) as temporary:
        directory = Path(temporary)
        path = directory / model.path.name
        record = directory / "build-receipt.json"
        raw = (model.path.parent / record.name).read_bytes()
        original = json.loads(raw)
        for name in original["commands"]:
            shutil.copyfile(model.path.parent / (name + ".log"), directory / (name + ".log"))
        record.write_bytes(raw)
        shutil.copyfile(model.path, path)
        path.chmod(0o700)
        with open_model(path) as checked:
            need(checked.identity == model.identity, "unchanged model copy refused")

        def reject(label, reason, data=raw):
            record.write_bytes(data)
            try:
                with open_model(path):
                    raise AssertionError("accepted tampered " + label)
            except ValueError as exc:
                need(reason in str(exc), f"wrong rejection for {label}: {exc!r}")
                rejections.append(dict(control=label, reason=reason))

        failure = directory / "build-failure.json"
        failure.touch()
        reject("failed-build", "build failure marker")
        failure.unlink()
        try:
            with open_model(path):
                failure.touch()
        except ValueError as exc:
            need("build failure marker" in str(exc) and failure.exists(), "wrong late marker rejection")
            rejections.append(dict(control="late-failed-build", reason="build failure marker"))
        else:
            raise AssertionError("accepted a model with a late build failure marker")
        failure.unlink()

        def field(label, reason, keys, value):
            changed = json.loads(raw)
            target = changed
            for key in keys[:-1]:
                target = target[key]
            target[keys[-1]] = value
            reject(label, reason, json.dumps(changed).encode())

        def logs(label, reason, changes):
            # Change *both* the log and the advertised hash to test semantic checks.
            changed = json.loads(raw)
            for stage, data in changes.items():
                (directory / (stage + ".log")).write_bytes(data)
                changed["commands"][stage]["output_sha256"] = sha(data)
            reject(label, reason, json.dumps(changed).encode())
            for stage in changes:
                name = stage + ".log"
                shutil.copyfile(model.path.parent / name, directory / name)

        reject("duplicate-field", "duplicate field", raw.replace(b"{", b'{"raw_profile":3,', 1))
        field("integer-true", "paired host result", ("second_host_result",), 1)
        field("extra-enable", "unexpected fields", ("undeclared_feature",), True)
        field("missing-manifest", "changed product manifest", ("manifest_sha256",), "0"*64)
        field("zero-source", "source identity", ("source_head",), "0"*40)
        inconsistent = dict(original, source_head=CONTRACT["source_head"], source_tree="1"*40)
        reject("wrong-tree", "commit and tree disagree", json.dumps(inconsistent).encode())
        ordered = original["ordered_rtl"]
        field("order", "ordered RTL", ("ordered_rtl",), [ordered[1], ordered[0], *ordered[2:]])
        role = next(path for path in original["actual_opens"] if path.endswith("/" + ordered[0]))
        field("changed-rtl", "actual RTL inputs", ("actual_opens", role), "0"*64)
        shifted = dict(original["actual_opens"])
        ver = next(name for name in shifted if name.endswith("/verilator_bin"))
        shifted[ver + ".other/verilator_bin"] = shifted.pop(ver)
        field("moved-tool-input", "Verilator component", ("actual_opens",), shifted)
        for component in ("verilator_bin", "verilated_std.sv", "verilated_std_waiver.vlt"):
            role = next(name for name in original["actual_opens"] if name.endswith("/" + component))
            field("mismatched-" + component, "Verilator component", ("actual_opens", role), sha(component.encode()))
        changed = json.loads(raw)
        for stage in ("verilator-version", "product-translate"):
            changed["commands"][stage]["argv"][0] += "-different"
        reject("other-launcher", "Verilator launcher", json.dumps(changed).encode())
        listing = (directory / "model-members.log").read_bytes()
        runtime = (directory / "runtime-members.log").read_bytes()
        logs("archive-swap", "archive ownership", {"model-members": runtime, "runtime-members": listing})
        rows = listing.splitlines(keepends=True)
        logs("moved-member", "archive ownership",
             {"model-members": b"".join(rows[:-1]), "runtime-members": runtime + rows[-1]})
        version = (directory / "verilator-version.log").read_bytes()
        logs("extra-version-line", "pinned Verilator", {"verilator-version": version + b"other\n"})
        report = (directory / "product-translate.log").read_bytes()
        for kind in ("Error", "Warning"):
            logs("frontend-" + kind, "frontend diagnostics",
                 {"product-translate": report + f"\n  %{kind}: injected\n".encode()})
        field("member-omission", "object inventory", ("model_members",), {})
        member = next(iter(original["model_members"]))
        field("zero-member", "object inventory", ("model_members", member), "0"*64)
        field("zero-header", "object inventory", ("header_sha256",), "0"*64)
        if model.profile.error_revoke:
            omit = {k: v for k, v in original.items() if k != "compile_inputs_sha256"}
            reject("missing-error-revoke-inventory", "requires a compile inventory", json.dumps(omit).encode())
            field("missing-read-failure", "paired host result", ("second_read_failure",), False)
            field("invalid-error-revoke", "paired host result", ("second_source_error_revoke",), 1)
            for stage, flag, reason in (
                ("product-translate", "-GENABLE_SECOND_SOURCE_ERROR_REVOKE=1'b1", "unexpected translation"),
                ("compile-dxa_cold_kpair_sim_runner", "-DAIGPU_DXA_SECOND_SOURCE_ERROR_REVOKE=1", "unexpected compile"),
            ):
                args = original["commands"][stage]["argv"].copy()
                args.remove(flag)
                field("missing-error-revoke-"+stage, reason, ("commands", stage, "argv"), args)
        if "resource_profile" in original:
            key = "compile_inputs_sha256"
            reason = "compilation input inventory"
            field("empty-compile-inputs", reason, (key,), {})
            if key in original:
                inventory = original[key]
                advertised = model.identity["compile_inputs"]
                need(advertised["entries"] == len(inventory)
                     and advertised["sha256"] == sha(json.dumps(
                         inventory, separators=(",", ":"), sort_keys=True).encode()), "wrong compile digest")
                base = "obj/V" + Path(ordered[-1]).stem
                for label, role in (("source", base + ".cpp"), ("model", base + ".o"),
                                    ("runtime", "obj/verilated_threads.o"), ("host", "dxa_cold_kpair_client.o"),
                                    ("model-archive", base + "__ALL.a"), ("runtime-archive", "obj/libverilated.a")):
                    changed = inventory.copy()
                    del changed[role]
                    field("missing-" + label, reason, (key,), changed)
                field("extra-input", reason, (key,), {**inventory, "obj/other.o": sha(b"other")})
                for label, value in (("zero", "0"*64), ("uppercase", "A"*64), ("boolean", True)):
                    field(label + "-input-hash", reason, (key, base + ".cpp"), value)
            else:
                advertised = model.identity["compile_inputs"]
                need(advertised["entries"] == 0 and advertised["sha256"] is None, "invented input inventory")
        field("boolean-exit", "unsuccessful build", ("commands", "link", "exit_code"), False)
        field("extra-object", "host link inputs", ("commands", "link", "argv", 1), "extra.o")
        main = ("commands", "compile-dxa_cold_kpair_sim_main", "argv")
        field("swapped-role", "compile role", (*main, -3), "wrong.cpp")
        argv = original["commands"][main[1]]["argv"]
        field("conflicting-define", "build flags", main, [*argv, "-DAIGPU_DXA_SECOND_HOST_RESULT=0"])
        field("extra-include", "compile role", main, [*argv[:-4], "-include", "other.h", *argv[-4:]])
        field("override-opt", "compile role", main, [*argv[:-4], "-O3", *argv[-4:]])
        field("system-include", "compile role", (*main, argv.index("-isystem")+1), "/other/include")
        translate = ("commands", "product-translate", "argv")
        frontend = original["commands"][translate[1]]["argv"]
        root = frontend[-1].removesuffix(ordered[-1])
        field("in-source-config", "out-of-tree", (*translate, 14), "-I" + root + "hw")
        field("disabled-assertions", "assertion settings", (*translate, 2), "--no-assert")
        field("split-size", "translation recipe", (*translate, frontend.index("--output-split")+1), "0")
        field("x-init", "translation recipe", (*translate, frontend.index("--x-initial")+1), "fast")
        make = original["commands"]["compile-product-rtl"]["argv"]
        field("object-compiler", "product compilation",
              ("commands", "compile-product-rtl", "argv", make.index("CXX=/usr/bin/g++")), "CXX=/usr/bin/clang++")
        if "resource_profile" in original:
            field("supervisor", "build supervisor", ("supervisor_sha256",), "0"*64)
            partial = {k: v for k, v in original.items() if k != "resource_profile"}
            reject("partial-profile", "unexpected fields", json.dumps(partial).encode())
            field("wrong-deadline", "lifetime", ("commands", "compile-product-rtl", "timeout_seconds"), 2000)
            field("missed-deadline", "lifetime", ("commands", "product-translate", "elapsed_ns"), 230*10**9+1)
        else:
            field("legacy-with-timeout", "stage fields", ("commands", "link", "timeout_seconds"), 180)
        field("wrong-elf-digest", "ELF differs", ("elf_sha256",), "0"*64)
        with path.open("ab") as stream:
            stream.write(b"\0")
        reject("changed-elf", "ELF differs")
        with (directory / "link.log").open("ab") as stream:
            stream.write(b"\n")
        reject("changed-log", "changed build log")
    return rejections


def test_rtl(args, evidence):
    evidence.update(workloads=[], direct=[], host_mutations={})
    identities = set()
    with open_model(args.model) as model:
        evidence["model"] = model.identity
        need(not args.demo_p248 or model.profile.error_revoke, "the demo requires a P248 error-revocation model")
        if args.inject_pair is not None:
            shape = Shape(args.m, args.k, args.n)
            need(1 <= args.inject_pair <= shape.pairs, "select a one-based pair within the declared shape")
            case = Case("custom", shape.m, shape.k, shape.n, read_bytes(args.a, shape.m*shape.k, exact=True),
                        read_bytes(args.b, shape.k*shape.n, exact=True), args.seed, args.encoding or "stored")
            _workload(args, evidence, case, model, identities, args.inject_pair)
        else:
            cases = list(smoke())
            first = _workload(args, evidence, cases[0], model, identities) / "pair-0001"
            _direct(args, evidence, model, first)
            evidence["host_mutations"]["complete"] = _mutations(first, model.profile, False)
            for case in cases[1:]:
                _workload(args, evidence, case, model, identities)
            for pair in (4, 2):
                failed = _workload(args, evidence, cases[2], model, identities, pair)
            evidence["host_mutations"]["device_failure"] = _mutations(failed / "pair-0002", model.profile, True)
            evidence["failed_write_control"] = _stale_failed_write(
                first, failed / "pair-0002", cases[2], 2, model.profile)
            if args.qualify:
                evidence["host_mutations"]["build_receipt"] = _receipt_controls(args.out, model)
                _host_column_swap(args, evidence, cases[1], model, identities)
                for case in (*directed(), *random_cases(16)):
                    _workload(args, evidence, case, model, identities)
                _workload(args, evidence, replace(cases[-1], name="stored-repeat", encoding="stored"),
                          model, identities)
                _workload(args, evidence, cases[-1], model, identities, 2)
    need(evidence["model_starts"] == len(identities) + len(evidence["direct"]), "wrong launch count")
    print(f"paired RTL model: {len(evidence['workloads'])} workload trials, "
          f"{len(evidence['direct'])} direct controls, {evidence['model_starts']} model starts")

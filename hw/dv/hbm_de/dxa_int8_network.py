# SPDX-License-Identifier: Apache-2.0
"""Two real GEMMs with host bias and activation, plus a late first-layer failure."""

import json
from random import Random
import struct
import time

from dxa_int8_cases import Case, need, sha
from dxa_int8_rtl import _exercise_error, _inspect_pair, _public_command
from dxa_gemm.model import open_model

SEEDS = dict(X=4127, W1=8129, W2=12239, b1=16381, b2=20507)
BOUNDS = dict(b1=4096, b2=8192)


def _draw(name, count, low, high):
    rng = Random(SEEDS[name])
    return [rng.randrange(low, high+1) for _ in range(count)]


def _inputs(root):
    for name, count in (("X", 5*19), ("W1", 19*9), ("W2", 9*5)):
        values = _draw(name, count, -128, 127)
        need(min(values) < 0 < max(values) and len(set(values)) >= 32, name+" lacks diversity")
        (root / (name+".i8")).write_bytes(struct.pack(f"{count}b", *values))
    bias = {}
    for name, count in (("b1", 9), ("b2", 5)):
        limit = BOUNDS[name]
        values = _draw(name, count, -limit, limit)
        need(all(-limit <= x <= limit for x in values), name+" outside signed bounds")
        (root / (name+".i32le")).write_bytes(struct.pack(f"<{count}i", *values))
        bias[name] = values
    return bias


def _reference(root, bias):
    """Independent scalar oracle over original signed bytes with bias-initialized sums."""
    def integers(name):
        return [x-256 if x > 127 else x for x in (root / (name+".i8")).read_bytes()]

    def affine(src, w, b, depth):
        result = []
        for r in range(5):
            for c, initial in enumerate(b):
                acc = initial
                for t in range(depth):
                    acc += src[r*depth+t] * w[t*len(b)+c]
                result.append(acc)
        return result

    pre = affine(integers("X"), integers("W1"), bias["b1"], 19)
    hidden = [0 if x <= 0 else 127 if x >= 127*256 else x >> 8 for x in pre]
    logits = affine(hidden, integers("W2"), bias["b2"], 9)
    return pre, hidden, logits


def _layer(args, evidence, model, trials, identities, directory, left, right, shape, invoke, previous=None):
    directory.mkdir()
    name = directory.name
    case = Case(name, *shape, left.read_bytes(), right.read_bytes(), encoding=args.encoding or "stored")
    output, trace, receipt = directory / "product.i32le", directory / "trace", directory / "report.json"
    if previous is not None:
        output.write_bytes(previous)
        before = output.stat()
    argv = list(map(str, [args.tool, "--model", model.path, *case.options(), "--encoding", case.encoding,
                          "--a", left, "--b", right, "--out", output, "--trace-dir", trace, "--report", receipt]))
    trial = dict(layer=name, shape=shape, argv=argv)
    trials.append(trial)
    start = time.monotonic_ns()
    code, stdout, stderr = invoke(argv)
    trial.update(command_ns=time.monotonic_ns()-start, exit_code=code)
    (directory / "client.out").write_bytes(stdout)
    (directory / "client.err").write_bytes(stderr)
    need(receipt.is_file(), f"{name}: no report, exit={code} stderr={stderr[-512:]!r}")
    report = json.loads(receipt.read_bytes())
    observed = report["observed"]
    evidence["model_starts"] += observed["starts"]
    trial.update(observed=observed, report_sha256=sha(receipt.read_bytes()), output_sha256=report["output_sha256"])
    need(report["tool"]["sha256"] == evidence["tool_sha256"] and report["model"] == model.identity
         and report["argv"] == argv and report["operands"]["a_sha256"] == sha(case.a)
         and report["operands"]["b_sha256"] == sha(case.b), name+" invocation identity")
    positions = case.positions()
    pairs = len(positions)//2
    need(code in (0, 2) and len(positions) % 2 == 0 and len(report["runs"]) == pairs
         and observed["confirmed_resets"] == observed["starts"] == len(list(trace.iterdir())) == pairs,
         f"{name}: incomplete layer, exit={code} stderr={stderr[-512:]!r}")
    for i, run in enumerate(report["runs"], 1):
        _inspect_pair(case, positions, trace, run, i, code == 2 and i == pairs, model, identities)
    if code:
        need(code == 2 and not stdout and b"status 5" in stderr and report["outcome"] == "device_failure"
             and report["partial"] is True and report["output_sha256"] is None
             and observed["complete_pairs"] == pairs-1 and observed["read_errors"] == 1,
             name+" unexpected failure")
        need(previous is not None and output.stat().st_ino == before.st_ino
             and output.stat().st_ctime_ns == before.st_ctime_ns and output.read_bytes() == previous,
             name+" missing or changed previous product")
        trial["retained_previous_sha256"] = sha(output.read_bytes())
        return None
    raw = output.read_bytes()
    need(not stderr and report["outcome"] == "complete" and report["output_sha256"] == sha(raw)
         and report["partial"] is False and observed["complete_pairs"] == pairs
         and observed["read_errors"] == 0, name+" invalid published product")
    return struct.unpack(f"<{case.m*case.n}i", raw)


def _bias(product, values):
    result = [x + values[i % len(values)] for i, x in enumerate(product)]
    need(all(-(1 << 31) <= x < 1 << 31 for x in result), "biased result outside signed INT32")
    return result


def _pipeline(args, evidence, model, identities, bias, name, invoke, previous=None):
    root = args.out / name
    root.mkdir()
    trial = dict(calls=[])
    evidence[name] = trial
    first = _layer(args, evidence, model, trial["calls"], identities, root / "layer1",
                   args.out / "X.i8", args.out / "W1.i8", (5, 19, 9), invoke, previous)
    if first is None:
        return None
    start = time.monotonic_ns()
    pre = _bias(first, bias["b1"])
    hidden = [min(127, max(0, x // 256)) for x in pre]
    need(all(0 <= x <= 127 for x in hidden), "activation outside signed INT8")
    trial["host_activation_ns"] = time.monotonic_ns()-start
    intermediate = root / "H.i8"
    intermediate.write_bytes(bytes(hidden))
    second = _layer(args, evidence, model, trial["calls"], identities, root / "layer2",
                    intermediate, args.out / "W2.i8", (5, 9, 5), invoke)
    if second is None:
        return None
    start = time.monotonic_ns()
    logits = _bias(second, bias["b2"])
    trial["host_final_bias_ns"] = time.monotonic_ns()-start
    return pre, hidden, logits


def test_network(args, evidence):
    evidence.update(workload="host-orchestrated integer network", seeds=SEEDS, absolute_bias_bounds=BOUNDS)
    identities = set()
    with open_model(args.model) as model:
        evidence["model"] = model.identity
        bias = _inputs(args.out)
        evidence.update(bias=bias, input_sha256={p.name: sha(p.read_bytes()) for p in sorted(args.out.iterdir())})
        actual = _pipeline(args, evidence, model, identities, bias, "healthy", _public_command)
        need(actual is not None and len(evidence["healthy"]["calls"]) == 2, "healthy layers incomplete")
        expected = _reference(args.out, bias)
        for label, values, want in zip(("pre", "hidden", "logits"), actual, expected, strict=True):
            for i, (a, b) in enumerate(zip(values, want, strict=True)):
                row, column = divmod(i, 5 if label == "logits" else 9)
                need(a == b, f"{label}[{row},{column}] expected {b}, got {a}")
        pre, hidden, logits = actual
        need(min(pre) < 0 < max(pre) and {0, 127} <= set(hidden) and len(set(hidden)-{0}) >= 10
             and min(logits) < 0 < max(logits) and len(set(logits)) == 25, "weak activation or logits")
        result = struct.pack("<25i", *logits)
        (args.out / "healthy" / "logits.i32le").write_bytes(result)
        evidence["healthy"].update(pre=pre, hidden=hidden, hidden_sha256=sha(bytes(hidden)),
                                   logits=logits, logits_sha256=sha(result))
        print(f"host-orchestrated integer network: 25 exact logits, sha256={sha(result)}", flush=True)
        previous = (args.out / "healthy" / "layer1" / "product.i32le").read_bytes()
        blocked = _pipeline(args, evidence, model, identities, bias, "blocked",
                            lambda argv: _exercise_error(argv, 6), previous)
        calls = evidence["blocked"]["calls"]
        need(blocked is None and len(calls) == 1 and calls[0]["exit_code"] == 2
             and calls[0]["retained_previous_sha256"] == evidence["healthy"]["calls"][0]["output_sha256"]
             and sorted(p.name for p in (args.out / "blocked").iterdir()) == ["layer1"],
             "dependent activation, layer or logits escaped a failed first layer")
        need(evidence["model_starts"] == len(identities) == 14, "incorrect network launch count")
        print("late first-layer error blocked activation and the second call despite a valid prior product")

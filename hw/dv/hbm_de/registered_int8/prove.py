# SPDX-License-Identifier: Apache-2.0
"""Prove registered INT8 leaf arithmetic and transfers with Yosys built-in read_slang and Z3.

Run with python3 -I -S -B on Linux x86-64. Only this two-state, positive-edge leaf is checked.
The output is a fresh directory containing source identities, model files, every query and all logs.
"""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[4]
HERE = Path("hw/dv/hbm_de/registered_int8")
SUPERVISOR = Path("sw/common/dxa_process.py")
ROSTER = Path("sim/common/dxa_cold_kpair/product-rtl.json")
PKG = Path("hw/rtl/tcu/v2/VX_tcu_v2_pkg.sv")
DUT = Path("hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_int8_dot_acc.sv")
HEADERS = {
    Path("hw/rtl/VX_platform.vh"): "0161f0a9d641fa2c562de7c429ddf4c2bcb518a437b04e5b1ad411bf1067407e",
    Path("hw/rtl/VX_scope.vh"): "14994f4f9bb6591bf03f2e52ded64351e9859c558919a14e83fe2c72d8fd9008",
}
STRACE = Path("/usr/bin/strace")
TOOLS = {
    "yosys": ("9011c9eb6af6df71dcedd4b8a35c4ffc28d882ac224907978e2fcea0380493bb",
              b"Yosys 0.69 (git sha1 9f75ca1f9, Release, GNU /usr/bin/c++ 11.4.0)"),
    "z3": ("c28f5598836fe6312ed4b25a98525fb58e2800d4c4f8117a1daeb04e6327686c", b"Z3 version 4.13.3 - 64 bit"),
    "strace": ("69f88291a4e47f258b8e32b089c919a247509f063ef3d6afe5389939051102b3", b"strace -- version 6.13"),
}
MUTATIONS = {
    "unsigned": ("{op_a[7], op_a}", "{1'b0, op_a}"),
    "unheld": ("end else if (enable) begin", "end else if (enable || valid_in) begin"),
}
WITNESSES = {
    "unsigned": "((left #x80)\n (right #x7f)\n (expected #xc080)\n (observed #x3f80))",
    "unheld": "((prior false)\n (en false)\n (offered true)\n (observed true))",
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    require(path.resolve(strict=True) == path and path.is_file(), f"invalid file {path}")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def encoded(obj):
    return (json.dumps(obj, sort_keys=True, indent=2) + "\n").encode()


def git(root, *args):
    return subprocess.check_output(["/usr/bin/git", "--no-replace-objects", "-C", str(root), *args],
                                   stdin=subprocess.DEVNULL, timeout=30,
                                   env={"PATH": os.defpath, "LC_ALL": "C", "GIT_OPTIONAL_LOCKS": "0"})


def snapshot(root, paths):
    require(git(root, "rev-parse", "--show-toplevel").decode().strip() == str(root), f"not a Git root {root}")
    require(not git(root, "status", "--porcelain", "-uall"), f"expected clean checkout {root}")
    head, tree = git(root, "rev-parse", "HEAD", "HEAD^{tree}").decode().splitlines()
    files = {}
    for path in paths:
        h = digest(root / path)
        require(h == hashlib.sha256(git(root, "show", f"{head}:{path}")).hexdigest(), f"uncommitted {path}")
        files[str(path)] = h
    return dict(root=str(root), head=head, tree=tree, files_sha256=files)


def check_registered_inputs(root, files):
    require(files[str(ROSTER)] == "98601f9047ffe8e12a3926c090f524a087bff8d205f33bcfa46606397c8a80fd",
            "unsupported cold K-pair product roster")
    roles = dict(json.loads((root / ROSTER).read_bytes()))
    require(all(files[str(p)] == roles[str(p)] for p in (PKG, DUT))
            and all(files[str(p)] == h for p, h in HEADERS.items()), "unexpected registered leaf inputs")


def identity(args):
    driver = snapshot(ROOT, [HERE / "prove.py", HERE / "obligations.py", SUPERVISOR])
    source = snapshot(args.source, [ROSTER, PKG, DUT, *HEADERS])
    files = source["files_sha256"]
    check_registered_inputs(args.source, files)
    tools = {}
    for name, path in (("yosys", args.yosys), ("z3", args.z3), ("strace", args.strace)):
        h = digest(path)
        require(h == TOOLS[name][0] and os.access(path, os.X_OK), f"unsupported {name} executable {path}")
        tools[name] = dict(path=str(path), sha256=h)
    return dict(driver=driver, source=source, tools=tools, python=sys.version,
                python_sha256=digest(Path(sys.executable).resolve()))


def inventory():
    """The expected labels and verdicts are independent of generated SMT and observed output."""
    result = {
        "transition": [
            ("reset", "unsat"), ("hold", "unsat"), ("sample", "unsat"), ("flush-true", "sat"),
            ("flush-false", "sat"), ("changing-input", "sat"), ("back-to-back", "sat"),
            ("masked-bubble", "sat"), ("conservation", "unsat"), ("reload", "sat"), ("positive-clamp", "sat"),
            ("positive-wrap", "sat"), ("negative-clamp", "sat"), ("negative-wrap", "sat"),
        ],
        "reduction": [(label, "unsat") for label in (
            "compressor3", "compressor4", "isolate-sum", "lane-map",
            "node-0", "node-1", "node-2", "node-3", "final-add",
        )] + [("consistent", "sat"), ("composition", "unsat")],
        "narrowing": [(label, "unsat") for label in ("bounds", "overflow", "narrow", "zero", "magnitude")],
    }
    for name in ("unsigned", "unheld"):
        result["original-" + name] = [(name, "unsat")]
        result["control-" + name] = [(name, "sat")]
    for i in range(8):
        result[f"lane-{i}"] = [(f"lane-{i}-b-{j}-{kind}", verdict) for j in range(256)
                               for kind, verdict in (("reachable", "sat"), ("signed", "unsat"))]
    return result


def validate(label, raw, rows):
    expected = "".join(f"{name}\n{verdict}\n" for name, verdict in rows)
    if label.startswith("control-"):
        expected += WITNESSES[label.removeprefix("control-")] + "\n"
    require(raw == expected.encode(), f"{label}: wrong obligation, verdict or witness, see {label}.log")
    return Counter(raw.decode().splitlines()[1:2*len(rows):2])


def structure(path, dut, spec):
    modules = json.loads(path.read_bytes())["modules"]
    require(list(modules) == [spec.TOP], "unexpected hierarchy")
    mod = modules[spec.TOP]
    ports = mod["ports"]
    inputs = dict(clk=1, reset=1, enable=1, valid_in=1, a_int8_in=64, b_int8_in=64,
                  c_int32_in=32, accum_en=1, int_saturate=1)
    for role, required in (("input", inputs), ("output", spec.OUTPUTS)):
        require({k: len(v["bits"]) for k, v in ports.items() if v["direction"] == role} == required, role+" pins")
    bits = [b for p in ports.values() for b in p["bits"]]
    require(len(bits) == len(set(bits)) and all(type(b) is int for b in bits), "constant or aliased port")
    cells = list(mod["cells"].values())
    types = Counter(c["type"] for c in cells)
    allowed = {"$eq", "$neg", "$reduce_or", "$add", "$mux", "$pmux", "$and", "$dff", "$xor",
               "$or", "$logic_and", "$gt", "$lt", "$logic_or", "$logic_not", "$not"}
    require(not mod.get("memories") and types.keys() <= allowed, "unexpected memory or cell")
    require(all((path.parent / c["attributes"]["src"].split(":")[0]).resolve(strict=True) == dut
                for c in cells), "logic from unexpected source")
    flops = [c for c in cells if c["type"] == "$dff"]
    q = [b for ff in flops for b in ff["connections"]["Q"]]
    pins = [b for name in spec.OUTPUTS for b in ports[name]["bits"]]
    require(len(q) == len(set(q)) == len(pins) == 233 and set(q) == set(pins), "register output coverage")
    require(all(ff["connections"]["CLK"] == ports["clk"]["bits"] and int(ff["parameters"]["CLK_POLARITY"], 2) == 1
                for ff in flops), "expected only positive-edge clk registers")
    return dict(cells=types, registered_bits=len(q), inputs=inputs, outputs=spec.OUTPUTS)


def read_opens(log):
    # The built-in Slang frontend omits these inputs from Yosys -E dependency files.
    paths = []
    for row in log.read_text().splitlines():
        if not re.search(r'[.](?:sv|svh|v|vh)"', row) or " = -1 ENOENT " in row:
            continue
        match = re.fullmatch(r'\d+\s+openat\(AT_FDCWD, "([^"]+)", O_RDONLY\|O_CLOEXEC\) = \d+', row)
        require(match, "unrecognized source open " + row)
        paths.append(Path(match[1]))
    return paths


class Proof:
    def __init__(self, args, receipt):
        self.args = args
        self.out = args.output
        self.r = receipt
        self.deadline = time.monotonic() + 420
        self.r["identity"] = identity(args)
        self.r["environment"] = {"PATH": os.defpath, "LC_ALL": "C", "TMPDIR": str(self.out)}
        # Import the committed files even if the checkout has timestamp-valid stale bytecode.
        sys.pycache_prefix = str(self.out / "unused-cache")
        sys.path[:0] = [str(ROOT / HERE), str(ROOT / SUPERVISOR.parent)]
        import dxa_process
        import obligations
        require(Path(dxa_process.__file__) == ROOT / SUPERVISOR
                and Path(obligations.__file__) == ROOT / HERE / "obligations.py", "unexpected helper source")
        self.run_logged = dxa_process.run_logged
        self.spec = obligations
        self.expected = inventory()
        self.save("inventory.json", encoded(self.expected))

    def retain(self, path):
        self.r["files_sha256"][str(path.relative_to(self.out))] = digest(path)

    def save(self, name, raw):
        path = self.out / name
        with path.open("xb") as stream:
            stream.write(raw)
        self.retain(path)
        return path

    def step(self, label, command, limit):
        args = list(map(str, command))
        log = self.out / (label + ".log")
        timeout = min(limit, int(self.deadline - time.monotonic()))
        require(timeout > 0, "registered proof deadline")
        start = time.monotonic_ns()
        code, error = self.run_logged(args, cwd=self.out, output=log, timeout=timeout, env=self.r["environment"])
        elapsed = time.monotonic_ns() - start
        self.retain(log)
        self.r["steps"][label] = dict(argv=args, seconds_limit=timeout, elapsed_ns=elapsed, exit_code=code,
                                      error=error, peak_child_kib_so_far=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
        require(code == 0 and error is None and 0 < elapsed <= timeout * 10**9, f"{label} failed, see {log}")
        return log.read_bytes()

    def emit(self, label):
        src = self.args.source
        dut = src / DUT
        if label != "clean":
            old, new = MUTATIONS[label]
            text = dut.read_text()
            require(text.count(old) == 1 and new not in text, "wrong mutation site")
            (self.out / label).mkdir()
            dut = self.save(Path(label) / DUT.name, text.replace(old, new).encode())
            self.r["mutations"][label] = dict(original=old, substituted=new, copy=str(dut))
        net = self.out / (label + ".json")
        smt = self.out / (label + ".smt2")
        opens = self.out / (label + ".opens")
        top = self.spec.TOP
        command = (f"read_slang -DSYNTHESIS -DFORMAL -DVX_CFG_XLEN=64 -DVX_CFG_XLEN_64 -I{src}/hw/rtl "
                   f"--top {top} {src/PKG} {dut}; hierarchy -check -top {top}; proc; opt_clean; check -assert; "
                   f"dffunmap; write_json {net}; write_smt2 -stbv -wires {smt}")
        trace = [self.args.strace, "-qq", "-f", "-e", "trace=open,openat,openat2", "-s", "1024", "-o", opens]
        log = self.step("emit-" + label, [*trace, self.args.yosys, "-Q", "-p", command], 30)
        require(b"Build succeeded: 0 errors, 0 warnings" in log and b"Found and reported 0 problems." in log
                and not re.search(rb"(?im)^\s*(?:warning|error):", log), "frontend diagnostics")
        for file in (net, smt, opens):
            self.retain(file)
        actual = read_opens(opens)
        require(Counter(actual) == Counter([src / PKG, dut, *(src / h for h in HEADERS)]), "wrong source opens")
        result = structure(net, dut, self.spec)
        result["opened_sha256"] = {str(p): digest(p) for p in actual}
        self.r["models"][label] = result
        text = smt.read_text()
        require(f"(define-sort |{top}_s| () (_ BitVec 400))" in text, "unexpected state sort")
        for suffix in "auih":
            require(f"(define-fun |{top}_{suffix}| ((state |{top}_s|)) Bool true)" in text,
                    "nontrivial model constraints")
        require(not re.search(r"(?m)^[(](?:assert|check-sat|exit)", text), "solver commands inside model")
        return text

    def solve(self, label, model, batch):
        rows = self.expected[label]
        require(label not in self.r["proofs"], "duplicate proof group")
        query = batch.script(model)
        require(re.findall(r'(?m)^\(echo "([^"]+)"\)$', query.decode()) == [key for key, _ in rows],
                f"{label}: missing or reordered query")
        path = self.save(label + "-query.smt2", query)
        raw = self.step(label, [self.args.z3, path], 90)
        self.r["proofs"][label] = validate(label, raw, rows)

    def run(self):
        for tool, item in self.r["identity"]["tools"].items():
            log = self.step("version-" + tool, [item["path"], "-V" if tool == "yosys" else "--version"], 10)
            require(log.splitlines()[0] == TOOLS[tool][1], f"unexpected {tool} version")
        spec = self.spec
        clean = self.emit("clean")
        self.solve("transition", clean, spec.transition())
        self.solve("reduction", clean, spec.reduction())
        self.solve("narrowing", clean, spec.narrowing())
        for name in MUTATIONS:
            self.solve("original-" + name, clean, spec.control(name, False))
            self.solve("control-" + name, self.emit(name), spec.control(name, True))
        for i in range(8):
            self.solve(f"lane-{i}", clean, spec.lane(i))
        results = self.r["proofs"]
        require(list(results) == list(self.expected), "incomplete obligation inventory")
        totals = sum(results.values(), Counter())
        require(totals == Counter(sat=2061, unsat=2069), "wrong aggregate proof population")
        require(identity(self.args) == self.r["identity"], "source or tool identity changed during proof")
        files = {str(p.relative_to(self.out)): digest(p) for p in self.out.rglob("*") if not p.is_dir()}
        require(files == self.r["files_sha256"], "missing, extra or modified proof files")
        require(time.monotonic() <= self.deadline, "registered proof exceeded total deadline")
        partitions = sum(results[f"lane-{i}"]["unsat"] for i in range(8))
        return dict(groups=len(results), verdicts=totals, signed_partitions=partitions,
                    controls={k: WITNESSES[k] for k in self.r["mutations"]},
                    registered_bits=self.r["models"]["clean"]["registered_bits"])


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for field in ("source", "output", "yosys", "z3"):
        parser.add_argument("--" + field, type=Path, required=True)
    parser.add_argument("--strace", type=Path, default=STRACE,
                        help="Debian trixie 6.13+ds-1 amd64 executable (default /usr/bin/strace)")
    args = parser.parse_args()
    if Path(__file__) != ROOT / HERE / "prove.py":
        parser.error("use the committed registered_int8/prove.py entry point")
    if not (sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode
            and sys.version_info >= (3, 11) and sys.platform == "linux" and os.uname().machine == "x86_64"):
        parser.error("use Linux x86-64 Python 3.11+ with -I -S -B")
    for path in (*vars(args).values(), ROOT):
        if not path.is_absolute() or path != path.resolve() or not re.fullmatch(r"/[A-Za-z0-9_./+-]+", str(path)):
            parser.error(f"need canonical absolute paths without shell metacharacters, got {path}")
    if args.output.is_relative_to(args.source) or args.output.is_relative_to(ROOT):
        parser.error("output must be outside both source checkouts")
    args.output.mkdir(mode=0o700)
    start = time.monotonic_ns()
    receipt = dict(scope="registered INT8 dot, two-state positive-edge leaf", outcome="failed",
                   argv=[sys.executable, "-I", "-S", "-B", *sys.argv], cwd=os.getcwd(),
                   steps={}, proofs={}, mutations={}, models={}, files_sha256={})
    try:
        receipt["summary"] = Proof(args, receipt).run()
    except BaseException as error:
        receipt.update(error=repr(error), elapsed_ns=time.monotonic_ns()-start)
        with (args.output / "failure.json").open("xb") as stream:
            stream.write(encoded(receipt))
        raise
    receipt.update(outcome="passed", elapsed_ns=time.monotonic_ns()-start)
    with (args.output / "receipt.json").open("xb") as stream:
        stream.write(encoded(receipt))
    try:
        os.write(1, encoded(receipt["summary"]))
    except OSError:
        pass  # The complete receipt is already persisted.


if __name__ == "__main__":
    main()

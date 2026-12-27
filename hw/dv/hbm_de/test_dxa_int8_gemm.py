#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Qualify the built experimental command with a real cold pair ELF or named host-only checks."""

import argparse
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
import resource
import subprocess
import sys
import time
import zipfile


def _unsigned(text):
    if not re.fullmatch("0|[1-9][0-9]{0,9}", text) or int(text) >= 2**32:
        raise argparse.ArgumentTypeError("use a canonical unsigned 32-bit decimal integer")
    return int(text)


def _path(text):
    path = Path(os.path.abspath(text))
    if not text or path != Path(text).resolve():
        raise argparse.ArgumentTypeError("use a nonempty path without symlinks")
    return path


def _harness(args):
    here = Path(__file__).resolve().parent
    names = ["test_dxa_int8_gemm.py", "dxa_int8_cases.py",
             "dxa_int8_host.py" if args.host_only else "dxa_int8_rtl.py"]
    if args.network:
        names.append("dxa_int8_network.py")
    if args.compare_encodings or args.compare_tails:
        names.append("dxa_int8_compare.py")
    data = dict(sha256={name: sha256((here / name).read_bytes()).hexdigest() for name in names})
    if (here.parent.parent.parent / ".git").exists():
        def git(*argv):
            return subprocess.check_output(["git", "--no-replace-objects", *argv], cwd=here,
                                           text=True, timeout=15).strip()

        head, tree = git("rev-parse", "HEAD", "HEAD^{tree}").splitlines()
        data.update(source_head=head, source_tree=tree,
                    scripts_dirty=bool(git("status", "--porcelain", "-uall", "--", *names)))
    return data


def _check_demo(evidence):
    """Only a clean, same-revision P248 smoke run can finish the one-model demo."""
    model = evidence["model"]
    client, harness = evidence["client_build"], evidence["harness"]
    options = ["--second-source-windows", "--second-read-failure", "--second-source-error-revoke"]
    if (model["options"] != options or client["dirty"] is not False or harness.get("scripts_dirty") is not False
            or any(model[key] != role.get(key) for role in (client, harness) for key in ("source_head", "source_tree"))):
        raise ValueError("the demo needs the P248 model, client and DV from the same clean revision")
    expected = [(0, None)] * 6 + [(2, 4), (2, 2)]
    if (evidence["model_starts"] != 23 or len(evidence["direct"]) != 3
            or [(row["expected_exit"], row["injection_pair"]) for row in evidence["workloads"]] != expected):
        raise ValueError("incomplete P248 smoke population including middle and final read failures")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--tool", type=_path, required=True)
    parser.add_argument("--out", type=_path, required=True, help="fresh results directory")
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--model", type=_path, help="actual dxa-cold-kpair-sim with adjacent receipt and logs")
    scope.add_argument("--host-only", action="store_true")
    extra = parser.add_mutually_exclusive_group()
    extra.add_argument("--demo-p248", action="store_true", help="require a single-revision P248 smoke run")
    extra.add_argument("--qualify", action="store_true", help="exercise more real inputs")
    extra.add_argument("--network", action="store_true", help="run two layers and a blocked dependency")
    extra.add_argument("--compare-encodings", action="store_true",
                       help="alternate gzip modes over the same decoded data (100 model starts)")
    extra.add_argument("--compare-tails", action="store_true",
                       help="rotate stored, fixed and tail encodings with real read errors (75 model starts)")
    extra.add_argument("--inject-pair", type=_unsigned, help="one-based pair for a real second read error")
    for dim in ("m", "k", "n", "seed"):
        parser.add_argument("--"+dim, type=_unsigned)
    for matrix in ("a", "b"):
        parser.add_argument("--"+matrix, type=_path)
    parser.add_argument("--encoding", choices=("stored", "fixed", "tail"))
    args = parser.parse_args()
    if args.demo_p248 and not args.model:
        parser.error("--demo-p248 requires --model")
    custom = (args.a, args.b, args.m, args.k, args.n)
    if args.inject_pair is not None:
        if args.model is None or None in custom:
            parser.error("--inject-pair needs --model --a --b --m --k --n")
    elif any(x is not None for x in (*custom, args.seed)):
        parser.error("custom workload options require --inject-pair")
    elif args.encoding and not args.network:
        parser.error("--encoding needs --inject-pair or --network")
    if args.host_only and (args.qualify or args.network or args.compare_encodings):
        parser.error("--qualify, --network and --compare-encodings each require --model")
    if args.host_only and args.compare_tails:
        parser.error("--compare-tails requires --model")
    args.out.mkdir(mode=0o700)
    start = time.monotonic_ns()
    evidence = dict(scope="host-only" if args.host_only else "paired RTL model",
                    argv=sys.argv, outcome="failed", model_starts=0)
    print(f"DXA INT8 GEMM {evidence['scope']} evidence at {args.out}", flush=True)
    try:
        evidence["harness"] = _harness(args)
        if args.tool.resolve(strict=True) != args.tool or not zipfile.is_zipfile(args.tool):
            raise ValueError("build dxa-int8-gemm with wave16-dxa-int8-gemm before testing")
        with args.tool.open("rb") as stream:
            evidence["tool_sha256"] = file_digest(stream, "sha256").hexdigest()
        # Verification modules must come from the directory whose files we hash.
        # -B alone can still read a stale timestamp-matching bytecode file.
        sys.dont_write_bytecode = True
        sys.pycache_prefix = str(args.out / "unused-cache")
        here = Path(__file__).resolve().parent
        sys.path[:0] = [str(here), str(args.tool)]
        from dxa_gemm.model import CONTRACT
        evidence["client_build"] = {key: CONTRACT[key] for key in ("source_head", "source_tree", "dirty")}
        if args.host_only:
            from dxa_int8_host import test_host
            test_host(args.out, evidence)
        elif args.network:
            from dxa_int8_network import test_network
            test_network(args, evidence)
        elif args.compare_encodings:
            from dxa_int8_compare import compare_encodings
            compare_encodings(args, evidence)
        elif args.compare_tails:
            from dxa_int8_compare import compare_tails
            compare_tails(args, evidence)
        else:
            from dxa_int8_rtl import test_rtl
            test_rtl(args, evidence)
            if args.demo_p248:
                _check_demo(evidence)
                evidence["scope"] = "single P248 model smoke, no predecessor qualification"
        for name in evidence["harness"]["sha256"]:
            module = sys.modules["__main__" if name == Path(__file__).name else Path(name).stem]
            if Path(module.__file__).resolve() != here / name:
                raise ValueError(f"verification module came from another path: {name}")
        for name, module in sys.modules.copy().items():
            if name in ("dxa_gemm", "dxa_process") or name.startswith("dxa_gemm."):
                if not Path(module.__file__).is_relative_to(args.tool):
                    raise ValueError(f"expected {name} from the tested client archive")
        if _harness(args)["sha256"] != evidence["harness"]["sha256"]:
            raise ValueError("verification scripts changed during the trial")
        with args.tool.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != evidence["tool_sha256"]:
                raise ValueError("tested client archive changed during the trial")
        evidence["outcome"] = "passed"
    except (OSError, ValueError) as error:
        detail = f"{type(error).__name__}: {error}"
        if args.model and "client_build" in evidence and "model" not in evidence:
            detail += (" Supply a compatible dxa-cold-kpair-sim ELF, original adjacent build-receipt.json "
                       "and ten stage logs from a paired host-result build. See docs/designs/dxa_int8_gemm.md.")
        evidence.update(error=detail)
        print("DXA INT8 GEMM: " + detail, file=sys.stderr)
        return 1
    except BaseException as error:
        evidence.update(error=f"{type(error).__name__}: {error}")
        raise
    finally:
        evidence.update(elapsed_host_ns=time.monotonic_ns()-start,
                        driver_peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                        children_peak_rss_kib=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
        with (args.out / "receipt.json").open("x") as stream:
            stream.write(json.dumps(evidence, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    raise SystemExit(main())

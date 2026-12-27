#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Qualify the built experimental command with a real cold pair ELF or named host-only checks."""

import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import resource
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


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--tool", type=_path, required=True)
    parser.add_argument("--out", type=_path, required=True, help="fresh results directory")
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--model", type=_path, help="actual dxa-cold-kpair-sim with adjacent receipt and logs")
    scope.add_argument("--host-only", action="store_true")
    extra = parser.add_mutually_exclusive_group()
    extra.add_argument("--qualify", action="store_true", help="exercise more real inputs")
    extra.add_argument("--network", action="store_true", help="run two layers and a blocked dependency")
    extra.add_argument("--inject-pair", type=_unsigned, help="one-based pair for a real second read error")
    for dim in ("m", "k", "n", "seed"):
        parser.add_argument("--"+dim, type=_unsigned)
    for matrix in ("a", "b"):
        parser.add_argument("--"+matrix, type=_path)
    parser.add_argument("--encoding", choices=("stored", "fixed"))
    args = parser.parse_args()
    custom = (args.a, args.b, args.m, args.k, args.n)
    if args.inject_pair is not None:
        if args.model is None or None in custom:
            parser.error("--inject-pair needs --model --a --b --m --k --n")
    elif any(x is not None for x in (*custom, args.seed)):
        parser.error("custom workload options require --inject-pair")
    elif args.encoding and not args.network:
        parser.error("--encoding needs --inject-pair or --network")
    if args.host_only and (args.qualify or args.network):
        parser.error("--qualify and --network each require --model")
    args.out.mkdir(mode=0o700)
    start = time.monotonic_ns()
    evidence = dict(scope="host-only" if args.host_only else "paired RTL model",
                    argv=sys.argv, outcome="failed", model_starts=0)
    print(f"DXA INT8 GEMM {evidence['scope']} evidence at {args.out}", flush=True)
    try:
        if args.tool.resolve(strict=True) != args.tool or not zipfile.is_zipfile(args.tool):
            raise ValueError("build dxa-int8-gemm with wave16-dxa-int8-gemm before testing")
        with args.tool.open("rb") as stream:
            evidence["tool_sha256"] = file_digest(stream, "sha256").hexdigest()
        sys.path[:0] = [str(args.tool), str(Path(__file__).resolve().parent)]
        from dxa_gemm.model import CONTRACT
        evidence["client_build"] = {key: CONTRACT[key] for key in ("source_head", "source_tree", "dirty")}
        if args.host_only:
            from dxa_int8_host import test_host
            test_host(args.out, evidence)
        elif args.network:
            from dxa_int8_network import test_network
            test_network(args, evidence)
        else:
            from dxa_int8_rtl import test_rtl
            test_rtl(args, evidence)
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

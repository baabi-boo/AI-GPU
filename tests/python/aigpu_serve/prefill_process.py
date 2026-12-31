# SPDX-License-Identifier: Apache-2.0
"""Cross-process prefill, then cold decode using only the archived prefix."""

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np

from aigpu_serve import Filters, ModelOptions, Request, Sampling
from aigpu_serve.deployment import LocalCheckpoint, NativeDevice
from aigpu_serve.prefill import PrefillOptions, PrefillWorker, Receiver, Ticket

from model_fixture import base, export


def requests():
    prompt = (1, 4, 3, 6, 5, 11, 7)
    return [
        Request(f"job-{i}", (*prompt, last), Sampling(max_tokens=3, filters=Filters(temperature=0)),
                namespace="local-test")
        for i, last in enumerate((4, 5))
    ]


def start(config, root, output):
    with config.open() as model:
        with PrefillWorker(model, pages=4, options=PrefillOptions(compression=3)) as worker:
            with worker.prepare(requests()[:1]) as ready:
                ticket = ready.save("job-0", root / "prefix.kv")
                result = {"pid": os.getpid(), "ticket": ticket.as_record(), "stats": asdict(ready.stats)}
                result["projected"] = model.projected
                result["native"] = getattr(model.attention, "calls", 0)
    output.write_text(json.dumps(result))


def resume(config, root, source, output):
    pinned = json.loads(source.read_text())["ticket"]["sha256"]
    ticket = Ticket.reopen(root / "prefix.kv", expected_digest=pinned)
    with config.open() as model:
        with model.engine(pages=12, receiver=Receiver(model), audit=True) as engine:
            jobs = requests()
            items = engine.generate(jobs, prefixes={request.name: ticket for request in jobs})
            report = {"pid": os.getpid(), "counters": engine.snapshot()["counters"],
                      "native": getattr(model.attention, "calls", 0), "answers": [
                          {"tokens": item.require_success().tokens, "cached": item.usage.cached_tokens,
                           "logp": [choice.logprob for choice in item.choices]}
                          for item in items]}
    output.write_text(json.dumps(report))


def compare(root, family, native):
    first = json.loads((root / "start.json").read_text())
    second = json.loads((root / "resume.json").read_text())
    if first["pid"] == second["pid"] or first["projected"]:
        raise AssertionError(first)
    if first["stats"]["forwarded_tokens"] != 7 or second["counters"]["prefill_inputs"] != 2:
        raise AssertionError((first, second))
    if native and (first["native"], second["native"]) != (1, 6):
        raise AssertionError((first["native"], second["native"]))
    options = ModelOptions(page_size=2, latent_cache=family.startswith("deepseek"))
    with LocalCheckpoint(root / "model", options=options).open() as model:
        with model.engine(pages=12) as engine:
            expected = engine.generate(requests())
    errors = []
    for item, gold in zip(second["answers"], expected, strict=True):
        if tuple(item["tokens"]) != gold.require_success().tokens or item["cached"] != 7:
            raise AssertionError((item, gold))
        ideal = np.asarray([choice.logprob for choice in gold.choices])
        np.testing.assert_allclose(item["logp"], ideal, rtol=4e-5, atol=4e-6)
        errors.append(float(np.max(np.abs(ideal - item["logp"]))))
    print(family, "native calls", first["native"], second["native"], "wire bytes", first["ticket"]["wire_bytes"],
          "cached", second["counters"]["prefix_import_tokens"], "max logprob error", max(errors),
          "tokens", [item["tokens"] for item in second["answers"]], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("library", nargs="?", type=Path)
    parser.add_argument("module", nargs="?", type=Path)
    parser.add_argument("--stage", choices=("start", "resume"))
    parser.add_argument("--model-family", choices=("llama", "deepseek_v2"))
    parser.add_argument("--root", type=Path)
    args = parser.parse_args()
    if (args.module is None) != (args.library is None):
        parser.error("both the native library and matching image are required")
    artifacts = []
    if args.library is not None:
        if os.environ.get("VORTEX_DRIVER") != "simx":
            parser.error("set VORTEX_DRIVER=simx")
        artifacts = [str(args.library.absolute()), str(args.module.absolute())]
    if args.stage is not None:
        if args.root is None or args.model_family is None:
            parser.error("missing test case directory or model family")
        options = ModelOptions(page_size=2, latent_cache=args.model_family.startswith("deepseek"))
        native = NativeDevice(args.library, args.module, partitions=2) if artifacts else None
        config = LocalCheckpoint(args.root / "model", options=options, device=native)
        source = args.root / "start.json"
        if args.stage == "start":
            start(config, args.root, source)
        else:
            resume(config, args.root, source, args.root / "resume.json")
        return
    for family in ("llama", "deepseek_v2"):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            data = base(family, num_hidden_layers=1, first_k_dense_replace=0)
            export(root / "model", data, max_shard_bytes=16384)
            for stage in ("start", "resume"):
                argv = [sys.executable, "-B", "-W", "error", __file__, *artifacts, "--stage", stage,
                        "--model-family", family, "--root", folder]
                subprocess.run(argv, check=True, timeout=360)
            compare(root, family, bool(artifacts))


if __name__ == "__main__":
    main()

# SPDX-License-Identifier: Apache-2.0
"""Native routed attention with hot replacement, retired beams and rejected long proposals."""

import argparse
from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import InvalidIR, Tensor, adapters, decode as d, flash, kv, routing, rv64, simt
from aigpu_cc.decode.cli import main


POLICY = d.Policy(context=rv64.Tolerance(.002, .001))


def draw(seed, shape, dtype="fp16"):
    values = np.random.default_rng(seed).integers(-4, 5, size=shape)
    return Tensor.from_array(values*.125, dtype=dtype)


def example():
    spec = kv.Spec(3, 4, 2, 2, 2, 2, 4, dtype="fp16", rotary=kv.Rotary(2), history=3)
    source = d.linear(spec, draw(190, (16, 4)))

    def bank(rank, seed):
        settings = adapters.Target("qkv_weight", rank, precision="base", alpha=1.)
        recipe = adapters.Plan(source, adapters.Recipe([settings]))
        return recipe.bind({k: draw(seed+i, t.shape) for i, (k, t) in enumerate(recipe.parameters.items())})

    models = {"red": bank(1, 19), "blue": bank(2, 5)}
    model = routing.Model.build(models, policy=routing.Policy(granularity="batch"))
    layer = d.Plan(model.plan, kv.Plan(spec), d.Packing(grouped=True))
    return layer, model, model.replace({"red": bank(1, 13)})


def chain():
    plan, model, updated = example()
    start = d.Turn(model, [
        d.Request("alice", "red", draw(1, (2, 4)), action="start", accept=1),
        d.Request("bob", "blue", draw(2, (2, 4)), action="start", position=19),
    ])
    fork = d.Turn(model, [
        d.Request("bob", "blue", draw(3, (1, 4)), position=21),
        d.Request("carol", "red", draw(4, (1, 4)), action="fork", parent="alice"),
        d.Request("alice", "red", draw(5, (2, 4))),
    ])
    switch = d.Turn(updated, [
        d.Request("alice", "red", draw(6, (1, 4)), action="reset", position=2),
        d.Request("carol", "blue", draw(7, (2, 4)), action="reset"),
        d.Request("bob", "blue", None),
    ])
    finish = d.Turn(updated, [
        d.Request("dave", routing.BASE, draw(8, (2, 4)), action="start"),
        d.Request("bob", "blue", draw(9, (2, 4))),
        d.Request("alice", "red", None),
    ], retire=("carol",))
    return d.Schedule(plan.empty(), (start, fork, switch, finish), POLICY)


def proposal(state, model):
    return d.Prompt(state, model, [
        d.Request("alice", "red", draw(10, (7, 4)), accept=1),
        d.Request("bob", "blue", None),
    ], retire=("dave",), policy=POLICY)


def verify_run(case, folder, env, session):
    schedule = chain()
    settings = rv64.Options(
        block=16, max_blocks=1, wmma=simt.WarpPolicy(staging="direct"),
        flash=flash.Policy(keys=4, registers=1),
    )
    host = schedule.verify()
    image = rv64.compile_native(schedule.plan.graph, env, settings, timeout_s=420)
    case.assertEqual(sum(s.flash is not None for s in image.plan.stages), 1)
    results = schedule.run(image, session, folder/"chain", timeout_s=420)
    for actual, reference in zip(results.steps, host.steps, strict=True):
        case.assertEqual(actual.after, reference.after)
        case.assertTrue(all(c.exact for c in actual.projections))
        case.assertTrue(all(c.exact for c in actual.device.schedule))
    case.assertEqual(results.final.cache.position, (2, 24, 3))
    case.assertEqual(results.final.cache.evicted, (0, 1, 0))
    # The same resident image switch is available as a transactional
    # API, with one checked durable successor even when two slots reset.
    prior = results.steps[1].after
    store = d.Store(schedule.plan, schedule.turns[1].model, state=prior)
    update = schedule.turns[2]
    switch = store.prepare_switch(store.read(), {"red": update.model.banks["red"]},
                                  update.requests, policy=POLICY)
    actual = d.Completion(switch.step, d.Results(switch.step.schedule, (results.steps[2],)))
    published = store.commit(switch, actual)
    case.assertEqual(published.state, results.steps[2].after)
    case.assertEqual(published.model.digest, update.model.digest)
    case.assertEqual(published.needs_reset, ())
    replayed = schedule.replay(image, folder/"chain", expected_sha256=results.digest)
    case.assertEqual(results, replayed)
    with case.assertRaisesRegex(InvalidIR, "original scheduled module"):
        d.audit(replayed)
    audit = d.audit(replayed, module=image)
    case.assertEqual(audit.describe()["forks"], 1)
    case.assertEqual(audit.describe()["resets"], 2)
    first = results.steps[0]
    requests = first.step.turn.requests
    renamed = replace(first.step.turn, requests=(replace(requests[0], key="eve"), *requests[1:]))
    other = d.Step(schedule.initial, renamed)
    case.assertEqual(first.step.inputs, other.inputs)
    with case.assertRaisesRegex(InvalidIR, "another request"):
        d.replay(other, image, folder/"chain"/"turn-0", expected_sha256=first.digest, policy=POLICY)
    pin = d.save(results.final, folder/"checkpoint")
    restored = d.load(schedule.plan, folder/"checkpoint", expected_sha256=pin)
    case.assertEqual(restored, host.final)
    prompt = proposal(restored, schedule.turns[-1].model)
    completion = prompt.run(image, session, folder/"proposal", timeout_s=420)
    case.assertEqual(completion.after, prompt.verify().after)
    case.assertEqual(completion.after.lane("alice").position, 4)
    case.assertEqual(completion.results.final.lane("alice").position, 10)
    case.assertEqual(completion.accepted()["alice"].type.shape, (4, 1, 2))
    case.assertEqual(completion.contexts["alice"].type.shape, (4, 7, 2))
    case.assertTrue(all(c.exact for step in completion.results.steps for c in step.device.schedule))
    checked = prompt.replay(image, folder/"proposal", expected_sha256=completion.digest)
    case.assertEqual(checked, completion)
    with case.assertRaises(InvalidIR):
        prompt.replay(image, folder/"proposal", expected_sha256=results.digest)
    print(json.dumps({"stages": len(image.plan.stages), "chain": results.describe(), "audit": audit.digest,
                      "proposal": completion.describe()}), flush=True)
    return image


def verify_cli(case, folder, env, module):
    schedule = chain()
    start = schedule.turns[0]
    prompt = d.Prompt(schedule.initial, start.model, start.requests, policy=POLICY)
    (folder/"spec.json").write_bytes(schedule.plan.spec.dumps())
    digest = routing.Archive(start.model).write(folder/"deployment")
    request = d.save_proposal(prompt, folder/"control")
    module.write(folder/"module")

    def invoke(command, *extra):
        args = [
            command, folder/"deployment", folder/"spec.json", "--sha256", digest, "--grouped",
            "--proposal", folder/"control", "--proposal-sha256", request, "--timeout", 420,
            "--module", folder/"module", "--module-sha256", module.digest(),
            "--rtol", POLICY.context.rtol, "--atol", POLICY.context.atol, "--audit",
            "--trace", "bob", 0, 1, *extra,
        ]
        with redirect_stdout(StringIO()) as log:
            case.assertEqual(main(list(map(str, args))), 0)
        return json.loads(log.getvalue())

    report = invoke("run", "--build", env.build, "--runtime", env.runtime,
                    "--output", folder/"cli-run", "--cache-out", folder/"cli-cache")
    digest_run = report["response_sha256"]
    replay = invoke("verify", "--run", folder/"cli-run", "--run-sha256", digest_run)
    case.assertEqual(digest_run, replay["response_sha256"])
    case.assertEqual(report["isolation_sha256"], replay["isolation_sha256"])
    case.assertEqual(report["trace"]["position"], 20)
    cache = d.load(schedule.plan, folder/"cli-cache", expected_sha256=report["cache_sha256"])
    case.assertEqual(cache, prompt.verify().after)
    print(json.dumps({k: report[k] for k in ("response_sha256", "isolation_sha256",
                                              "instructions", "total_simx_max_cycles")}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    environment = rv64.Environment.open(args.build, args.runtime)
    with TemporaryDirectory(dir=environment.build) as root:
        with rv64.Session(environment, build_timeout_s=420) as native:
            image = verify_run(unittest.TestCase(), Path(root), environment, native)
        verify_cli(unittest.TestCase(), Path(root), environment, image)

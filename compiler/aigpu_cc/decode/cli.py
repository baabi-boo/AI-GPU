# SPDX-License-Identifier: Apache-2.0
"""Build and exercise a sequence-owned adapter and KV attention program."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from .. import kv, routing, rv64
from ..bundle import publish_new, read_file
from ..cli import _Once, _print
from ..ir import InvalidIR, dumps
from ..ir.codec import decode_json
from ..kv.config import MAX_SPEC
from .archive import load, save
from .isolation import audit
from .plan import Plan
from .projection import Packing, ROLES
from .schedule import Limits
from .step import Step
from .verify import Policy
from .workload import load_proposal, read_prompt, save_proposal, write_contexts


def _program(args):
    model = routing.Archive.read(args.deployment, expected_sha256=args.sha256).model
    spec = kv.Spec.loads(read_file(args.spec, limit=MAX_SPEC))
    packing = Packing(args.order or ROLES, args.grouped)
    return model, Plan(model.plan, kv.Plan(spec), packing)


def _state(args, plan):
    if (args.cache is None) != (args.cache_sha256 is None):
        raise InvalidIR("supply --cache and --cache-sha256 together")
    if args.cache is None:
        return plan.empty()
    return load(plan, args.cache, expected_sha256=args.cache_sha256)


def _history(args):
    model, plan = _program(args)
    result = {"plan": plan.describe(), "plan_sha256": plan.digest,
              "model_sha256": model.digest, "labels": plan.router.labels}
    if args.command == "graph":
        publish_new(args.output, dumps(plan.graph))
    else:
        state = _state(args, plan)
        if args.command == "retain":
            state = state.retain(args.keys)
        elif args.command == "rewind":
            counts = decode_json(read_file(args.lengths, limit=MAX_SPEC), limit=MAX_SPEC)
            state = state.rewind(counts)
        if args.command != "status":
            result["cache_sha256"] = save(state, args.output)
        result.update(state=state.describe(), snapshot_sha256=state.digest,
                      needs_reset=state.incompatible(model))
    _print(result)


def _read(args):
    if (args.proposal is None) != (args.proposal_sha256 is None):
        raise InvalidIR("supply --proposal and --proposal-sha256 together")
    if args.proposal is not None and args.tokens is not None:
        raise InvalidIR("use --tokens only with a request document")
    model, plan = _program(args)
    initial = _state(args, plan)
    limits = Limits(
        max_turns=args.max_turns, max_transfer_bytes=args.max_transfer_bytes,
        max_work=args.max_work, max_selection_work=args.max_projection_work,
        max_visible_scores=args.max_visible_scores,
    )
    policy = Policy(context=rv64.Tolerance(args.rtol, args.atol))
    options = dict(policy=policy, limits=limits, max_bytes=args.read_bytes)
    if args.proposal is not None:
        return load_proposal(initial, model, args.proposal, expected_sha256=args.proposal_sha256, **options)
    return read_prompt(initial, model, args.requests, args.tokens, **options)


def _inspect(args):
    prompt = _read(args)
    report = {"prompt_sha256": prompt.digest, "prompt": prompt.describe()}
    if args.command == "pack":
        report["proposal_sha256"] = save_proposal(prompt, args.output)
    elif args.command == "inputs":
        if len(prompt.schedule.turns) != 1:
            raise InvalidIR("export a single physical step, multiple calls need verified prior KV outputs")
        step = Step(prompt.before, prompt.schedule.turns[0])
        receipt = step.write(args.output)
        report.update(step=step.describe(), step_sha256=step.digest, digests=dict(receipt.digests))
    else:
        report["placements"] = [layout.describe() for layout in prompt.schedule.layouts]
    _print(report)


def _compute(args, prompt):
    if args.command == "check":
        return prompt.verify(), None
    module = rv64.Module.read(args.module, expected_sha256=args.module_sha256, timeout_s=args.timeout)
    if args.command == "run":
        env = rv64.Environment.open(args.build, args.runtime)
        with rv64.Session(env, build_timeout_s=args.timeout) as session:
            result = prompt.run(module, session, args.output, timeout_s=args.timeout)
    else:
        result = prompt.replay(module, args.run, expected_sha256=args.run_sha256)
    return result, module


def _trace(prompt, spec):
    if spec is None:
        return None
    key, head, row = spec
    head, row = int(head), int(row)
    lengths = {r.key: r.active for r in prompt.requests}
    if not 0 <= head < prompt.before.plan.spec.heads or not 0 <= row < lengths.get(key, 0):
        raise InvalidIR("select a valid sequence key, head and query within the proposal")
    return key, head, row


def _run(args):
    if args.accepted_only and args.contexts is None:
        raise InvalidIR("use --accepted-only with --contexts")
    prompt = _read(args)
    watch = _trace(prompt, args.trace)
    if args.contexts is not None:
        if not any(r.accept if args.accepted_only else r.active for r in prompt.requests):
            raise InvalidIR("no context tensors selected for export")
    result, module = _compute(args, prompt)
    report = result.describe()
    if args.audit:
        proof = audit(result, module=module, limits=prompt.limits)
        report.update(isolation=proof.describe(), isolation_sha256=proof.digest)
    if watch is not None:
        report["trace"] = result.trace(*watch).describe()
    if args.contexts is not None:
        checkpoint = write_contexts(result, args.contexts, accepted_only=args.accepted_only)
        report["export_sha256"] = dict(checkpoint.digests)
    if args.cache_out is not None:
        report["cache_sha256"] = save(result.after, args.cache_out)
    _print(report)


def _requests(cmd):
    source = cmd.add_mutually_exclusive_group(required=True)
    source.add_argument("--requests", type=Path, action=_Once, help="ordered JSON proposal controls")
    source.add_argument("--proposal", type=Path, action=_Once, help="bound proposal directory")
    cmd.add_argument("--proposal-sha256", action=_Once)
    cmd.add_argument("--tokens", type=Path, action=_Once, help="named safetensors for active requests")
    cmd.add_argument("--read-bytes", type=int, default=256 << 20)
    cmd.add_argument("--max-turns", type=int, default=Limits().max_turns)
    cmd.add_argument("--max-transfer-bytes", type=int, default=Limits().max_transfer_bytes)
    cmd.add_argument("--max-work", type=int, default=Limits().max_work)
    cmd.add_argument("--max-projection-work", type=int, default=Limits().max_selection_work)
    cmd.add_argument("--max-visible-scores", type=int, default=Limits().max_visible_scores)
    cmd.add_argument("--rtol", type=float, default=Policy().context.rtol)
    cmd.add_argument("--atol", type=float, default=Policy().context.atol)


def parser():
    root = argparse.ArgumentParser(prog="aigpu-decode", description=__doc__, allow_abbrev=False)
    actions = root.add_subparsers(dest="command", required=True)

    def command(name, text, func):
        cmd = actions.add_parser(name, help=text, allow_abbrev=False)
        cmd.set_defaults(func=func)
        cmd.add_argument("deployment", type=Path, help="adapter deployment with batch selection")
        cmd.add_argument("spec", type=Path, help="streaming KV layer specification")
        cmd.add_argument("--sha256", required=True, action=_Once, help="adapter archive digest")
        cmd.add_argument("--order", nargs=3, choices=ROLES, action=_Once, help="projected plane order")
        cmd.add_argument("--grouped", action="store_true", help="split packed channels per KV group")
        if name in ("graph", "retain", "rewind", "pack", "inputs", "run"):
            cmd.add_argument("-o", "--output", type=Path, required=True, action=_Once)
        if name != "graph":
            require = name in ("retain", "rewind")
            cmd.add_argument("--cache", type=Path, required=require, action=_Once)
            cmd.add_argument("--cache-sha256", required=require, action=_Once)
        if func in (_run, _inspect):
            _requests(cmd)
        return cmd

    command("graph", "publish one static graph with dynamic table and cache inputs", _history)
    command("status", "show which sequences require a reset before using this model", _history)
    order = command("retain", "retain and reorder named owners without relabeling", _history)
    order.add_argument("--keys", nargs="+", action=_Once, required=True)
    undo = command("rewind", "remove a suffix only if all required KV rows remain", _history)
    undo.add_argument("--lengths", type=Path, action=_Once, required=True, help="JSON {key: remove_count}")
    command("pack", "bind named request payloads to the selected model and snapshot", _inspect)
    command("plan", "preflight all physical calls and inspect lane placement", _inspect)
    command("inputs", "export arguments for a one-call prompt", _inspect)
    for name, text in (("check", "execute and check the packed host graph"),
                       ("run", "execute native RV64 online attention on SimX"),
                       ("verify", "reproduce a pinned decoder transcript offline")):
        cmd = command(name, text, _run)
        cmd.add_argument("--trace", nargs=3, action=_Once, metavar=("KEY", "HEAD", "ROW"))
        cmd.add_argument("--audit", action="store_true", help="check all lanes against singleton replays")
        cmd.add_argument("--cache-out", type=Path, action=_Once)
        cmd.add_argument("--contexts", type=Path, action=_Once)
        cmd.add_argument("--accepted-only", action="store_true")
        if name == "check":
            continue
        cmd.add_argument("--module", type=Path, action=_Once, required=True)
        cmd.add_argument("--module-sha256", action=_Once, required=True)
        cmd.add_argument("--timeout", type=int, default=300)
        if name == "run":
            cmd.add_argument("--build", type=Path, action=_Once, required=True)
            cmd.add_argument("--runtime", type=Path, action=_Once)
        else:
            cmd.add_argument("--run", type=Path, action=_Once, required=True)
            cmd.add_argument("--run-sha256", action=_Once, required=True)
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        args.func(args)
    except (ArithmeticError, OSError, ImportError, RuntimeError, ValueError) as exc:
        print(f"aigpu-decode: {exc}", file=sys.stderr)
        return 1
    return 0

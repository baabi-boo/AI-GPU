# SPDX-License-Identifier: Apache-2.0
"""Run local checkpoint diagnostics, evaluation, generation and HTTP service."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import asdict
import os
import signal
import sys

from . import cli_options as options
from .config import read_object
from .distribution import Filters
from .errors import ResourceLimit, ServingError, check, number, state
from .evaluation import Evaluator, emit, input_rows
from .http_server import HttpOptions, LocalServer
from .protocol import read_json
from .requests import Request
from .sampling import Sampling


def build_parser():
    parser = argparse.ArgumentParser(
        prog="python -m aigpu_serve", allow_abbrev=False,
        description="Run a local B2 decoder. Output is UTF-8 JSON Lines. Sizes accept bytes, KiB, MiB and GiB.")
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name, description, run, *, inference=True, text=True, chat=False, engine=False):
        command = commands.add_parser(
            name, help=description, description=description, allow_abbrev=False,
            formatter_class=argparse.ArgumentDefaultsHelpFormatter)
        options.add_model(command, inference=inference, codec_only=name == "tokenize")
        if text:
            options.add_text(command, chat=chat)
        if engine:
            options.add_engine(command)
        command.set_defaults(run=run)
        return command

    inspect = add("inspect", "Validate local checkpoint metadata and show KV requirements",
                  _inspect, inference=False, text=False)
    inspect.add_argument("--scan", action="store_true", help="decode and check all weights")
    inspect.add_argument("--inventory", action="store_true", help="include every expected tensor shape")
    from .quantize.command import add_commands as add_quantization_commands
    add_quantization_commands(commands)
    add("plan", "Plan text service limits without launching a device", _plan, engine=True, chat=True)
    tokenize = add("tokenize", "Encode plain text or a chat conversation", _tokenize, chat=True,
                   inference=False)
    options.add_input(tokenize, messages=True)
    generate = add("generate", "Generate from IDs, plain text or chat messages", _generate,
                   chat=True, engine=True)
    options.add_input(generate, messages=True)
    options.add_sampling(generate)
    generate.add_argument("--variant", help="select a public model ID from --adapter-manifest")
    from .prefix_command import add_commands
    add_commands(commands, add, generate)
    from .beam.command import add_search, run_corpus
    beam = add("beam", "Rank continuations with shared KV pages", _beam, chat=True)
    options.add_input(beam, messages=True)
    options.add_sampling(beam, beam=True)
    beam.add_argument("--variant", help="select a public model ID from --adapter-manifest")
    add_search(beam)
    corpus = add("beam-batch", "Rank one prompt at a time from a local JSONL file", run_corpus, chat=True)
    add_search(corpus)
    options.add_jsonl(corpus)
    corpus.add_argument("--keep-going", action="store_true", help="continue after a request error")
    score = add("score", "Score a document, optionally with a context prefix", _score)
    options.add_input(score)
    options.add_evaluation(score, ranking=False)
    score.add_argument("--prefix", type=int, default=1, help="skip this many positions including any BOS")
    rank = add("rank", "Rank completions of the same prefix", _rank)
    options.add_input(rank)
    options.add_evaluation(rank, score=False)
    choices = rank.add_mutually_exclusive_group(required=True)
    choices.add_argument("--choice", action="append", help="text suffix, repeatable")
    choices.add_argument("--choice-ids", action="append", type=options.token_list, help="ID suffix, repeatable")
    evaluate = add("evaluate", "Stream JSONL documents and ranking questions", _evaluate)
    options.add_jsonl(evaluate)
    options.add_evaluation(evaluate)
    evaluate.add_argument("--ids-only", action="store_true", help="accept raw ID arrays without a tokenizer")
    from .quality.command import add_comparison
    add_comparison(add)
    batch = add("batch", "Stream one completion request object per JSON line", _batch,
                chat=True, engine=True)
    options.add_jsonl(batch)
    batch.add_argument("--keep-going", action="store_true", help="report individual request errors and continue")
    serve = add("serve", "Start a loopback text and chat server", _serve, chat=True, engine=True)
    options.add_http(serve)
    serve.add_argument("--reload-adapters", action="store_true",
                       help="reload the configured adapter manifest on SIGHUP")
    return parser


def _inspect(args, target):
    emit(target.inspect(scan=args.scan, inventory=args.inventory))


def _plan(args, target):
    emit(options.deployment(args, target).describe())


def _messages(args):
    check(args.template, "chat input requires --template")
    check(args.messages.is_file(), "expected a JSON chat file")
    with args.messages.open("rb") as stream:
        data = stream.read((1 << 20) + 1)
    check(len(data) <= 1 << 20, "chat file too large", ResourceLimit)
    value = read_json(data)
    check(set(value) == {"messages"}, "expected a single messages array field")
    return value["messages"]


def _input_options(args):
    if args.messages is None:
        check(args.template is None and args.system is None,
              "--template and --system require --messages for this command")
    else:
        check(not args.bos, "chat templates control BOS insertion")
    if args.ids is not None:
        check(not args.bos, "raw generation and detokenization require explicit BOS IDs")


def _tokenize(args, target):
    _input_options(args)
    with target.weights() as store:
        codec_options = options.text_options(args)
        codec = codec_options.codec(target, store.config)
        size = target.context(store.config)
        if args.ids:
            ids = codec.check_prompt(args.ids, limit=size)
            emit({"text": codec.decode(ids), "count": len(ids)})
        else:
            if args.messages:
                items = _messages(args)
                chat = codec_options.chat(codec, store.config)
                ids = chat.encode(items, limit=size).ids
            else:
                ids = codec.encode(args.prompt, limit=size, bos=args.bos)
            emit({"tokens": ids, "count": len(ids), "max_model_len": size})


def _raw(args):
    check(args.byte_offset is None and args.tokenizer is None, "raw IDs bypass tokenizer options")


def _raw_request(args, model, models):
    _raw(args)
    check(not args.guided_choice and args.guided_regex is None and args.json_schema is None and not args.stop,
          "text options require --prompt or --messages")
    eos = tuple(dict.fromkeys((*model.config.eos, *(args.stop_ids or ()))))
    filters = Filters(temperature=args.temperature, top_k=args.top_k, top_p=args.top_p, min_p=args.min_p)
    sampling = Sampling(
        min_tokens=args.min_tokens, max_tokens=args.max_tokens, seed=args.seed, filters=filters,
        eos=eos, no_repeat_ngram=args.no_repeat_ngram_size,
        repetition_penalty=args.repetition_penalty, top_logprobs=args.logprobs or 0)
    selection = models.resolve(args.variant) if args.variant is not None else None
    return Request("generate", args.ids, sampling, timeout=args.timeout, adapter=selection)


def _raw_generate(args, app, ticket, limits):
    check(args.name is None and args.batch_delay is None and args.max_requests is None,
          "raw generation bypasses --name, --max-requests and --batch-delay")
    with app.runtime(transfers=limits) as (engine, models):
        job = _raw_request(args, engine.model, models)
        if args.stream:
            engine.submit(job, prefix=ticket)
            for event in engine.stream():
                if event.error is not None:
                    raise event.error
                part = {"sequence": event.sequence, "tokens": event.tokens, "finish_reason": event.finish}
                if args.logprobs is not None:
                    part["scores"] = [score.as_record() for score in event.choices]
                if event.usage is not None:
                    part["usage"] = asdict(event.usage)
                    if app.parallel is not None:
                        part["parallel"] = engine.model.counters()
                    if app.checkpoint.experts is not None:
                        part["experts"] = engine.model.counters()
                emit(part)
        else:
            tickets = None if ticket is None else {job.name: ticket}
            result, = engine.generate([job], prefixes=tickets)
            result.require_success()
            data = {"tokens": result.tokens, "finish_reason": result.finish, "usage": asdict(result.usage)}
            if args.logprobs is not None:
                data["scores"] = [score.as_record() for score in result.choices]
            if app.parallel is not None:
                data["parallel"] = engine.model.counters()
            if app.checkpoint.experts is not None:
                data["experts"] = engine.model.counters()
            emit(data)


def _generation_request(args, name):
    body = {key: getattr(args, key) for key in
            ("stream", "temperature", "min_tokens", "max_tokens", "top_p", "top_k", "min_p", "seed",
             "repetition_penalty", "no_repeat_ngram_size", "stop", "guided_choice", "guided_regex")}
    body["model"] = name
    if args.json_schema is not None:
        body["guided_json"] = read_object(args.json_schema, limit=65536)
    if args.stop_ids:
        body["stop_token_ids"] = list(args.stop_ids)
    if args.stream:
        body["stream_options"] = {"include_usage": True}
    chat = args.messages is not None
    if chat:
        body["messages"] = _messages(args)
        if args.logprobs is not None:
            body.update(logprobs=True, top_logprobs=args.logprobs)
    else:
        body["prompt"] = args.prompt
        if args.logprobs is not None:
            body["logprobs"] = args.logprobs
    return body, chat


def _beam(args, target):
    from .beam.command import command
    _input_options(args)
    check(args.variant is None or args.adapter_manifest is not None, "--variant requires --adapter-manifest")
    name = args.name if args.variant is None else args.variant
    with command(args, target, raw=args.ids is not None) as runner:
        if args.ids is not None:
            job = _raw_request(args, runner.model, runner.models)
            result = runner.run(job, name, logprobs=args.logprobs is not None, stream=args.stream)
        else:
            body, _ = _generation_request(args, name)
            result = runner.complete(body)
        emit(result)


def _generate(args, target):
    from .prefix_command import generation_prefix
    _input_options(args)
    app = options.deployment(args, target)
    check(args.variant is None or app.adapter_manifest is not None, "--variant requires --adapter-manifest")
    ticket, limits = generation_prefix(args, app)
    if args.ids is not None:
        return _raw_generate(args, app, ticket, limits)
    body, chat = _generation_request(args, app.name if args.variant is None else args.variant)
    with app.serve(transfers=limits) as service:
        with service.start(body, chat=chat, prefix=ticket) as call:
            if call.plan.streaming:
                for event in call.chunks():
                    emit(event)
            else:
                emit(call.response())


@contextmanager
def _evaluator(args, target, raw):
    with target.open() as model:
        if raw:
            _raw(args)
            codec = None
        else:
            codec = options.text_options(args).codec(target, model.config)
        yield Evaluator(model, options=options.evaluation(args), codec=codec)


def _score(args, target):
    with _evaluator(args, target, args.ids is not None) as evaluator:
        summary, examples = evaluator.document(args.ids or args.prompt, prefix=args.prefix)
        emit({**summary.as_record(), "examples": examples})


def _rank(args, target):
    raw = args.ids is not None
    check(raw == (args.choice_ids is not None), "use the same input type for prompt and choices")
    with _evaluator(args, target, raw) as evaluator:
        emit(evaluator.choices(args.ids or args.prompt, args.choice_ids or args.choice))


def _rows(args):
    return input_rows(args.input, line_bytes=args.line_bytes, max_rows=args.max_rows)


def _evaluate(args, target):
    with _evaluator(args, target, args.ids_only) as evaluator:
        for record in evaluator.corpus(_rows(args)):
            emit(record)


def _batch(args, target):
    app = options.deployment(args, target)
    completed = failed = 0
    with app.serve() as service:
        for index, body in _rows(args):
            body.setdefault("model", app.name)
            try:
                with service.start(body, chat="messages" in body) as call:
                    if call.plan.streaming:
                        for event in call.chunks():
                            emit({"line": index, "chunk": event})
                        emit({"line": index, "done": True})
                    else:
                        emit({"line": index, "response": call.response()})
                completed += 1
            except ServingError as exc:
                if not args.keep_going:
                    raise
                failed += 1
                emit({"line": index, "error": exc.as_record()})
        emit({"completed": completed, "failed": failed})
    return int(failed > 0)


@contextmanager
def _stop_flag(*, reload_adapters=False):
    """Keep blocking socket and worker cleanup outside the signal handler."""
    stopped = False
    requested = 0

    def stop(signum, frame):
        nonlocal stopped
        stopped = True

    def reload(signum, frame):
        nonlocal requested
        requested += 1

    previous = {}
    try:
        for sig in (signal.SIGINT, signal.SIGTERM):
            previous[sig] = signal.signal(sig, stop)
        if reload_adapters:
            check(hasattr(signal, "SIGHUP"), "SIGHUP unavailable on this host")
            previous[signal.SIGHUP] = signal.signal(signal.SIGHUP, reload)
        yield lambda: stopped, lambda: requested
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _serve(args, target):
    api_key = None
    if args.api_key_env is not None:
        api_key = os.environ.get(args.api_key_env)
        check(api_key is not None, "API key environment variable is unset")
    grace = number(args.grace, "shutdown grace", 0, 3600)
    http = HttpOptions(host=args.listen, port=args.port, max_clients=args.clients, io_timeout=args.io_timeout,
                       heartbeat=args.heartbeat, api_key=api_key, metrics=not args.no_metrics)
    app = options.deployment(args, target)
    check(not args.reload_adapters or app.adapter_manifest is not None,
          "--reload-adapters requires --adapter-manifest")
    with _stop_flag(reload_adapters=args.reload_adapters) as (stopped, reloads), app.serve() as service:
        server = LocalServer(service, http).start()
        try:
            emit({"status": "ready", "base_url": server.base_url, "model": app.name,
                  "backend": target.backend, "authentication": api_key is not None,
                  "logical_ranks": app.parallel.mesh.size if app.parallel else 1})
            consumed = 0
            while not stopped():
                state(not server.wait(.2), "HTTP listener stopped unexpectedly")
                state(service.dispatcher.accepting, "engine worker stopped unexpectedly")
                if reloads() != consumed and not stopped():
                    consumed = reloads()
                    try:
                        revision = service.reload_adapters()
                    except (ServingError, OSError) as exc:
                        # A third-party loader may quote malformed Unicode.
                        diagnostic = str(exc).encode("utf-8", "backslashreplace").decode("utf-8")
                        emit({"status": "reload_failed", "error": diagnostic}, output=sys.stderr)
                    else:
                        emit({"status": "reloaded", **asdict(revision)})
        finally:
            server.close(grace=grace)
        emit({"status": "stopped", "http": server.snapshot()["http"]})


def main(argv=None):
    try:
        args = build_parser().parse_args(argv)
        target = options.checkpoint(args) if getattr(args, "needs_model", True) else None
        return args.run(args, target) or 0
    except ServingError as exc:
        emit({"error": exc.as_record()}, output=sys.stderr)
        return 2 if exc.status < 500 else 1
    except BrokenPipeError:
        return 1
    except OSError as exc:
        emit({"error": {"code": "io_error", "message": str(exc)}}, output=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130

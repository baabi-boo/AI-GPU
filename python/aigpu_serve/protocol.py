# SPDX-License-Identifier: Apache-2.0
"""Strict local request planning for text and chat completion endpoints."""

from __future__ import annotations

from dataclasses import dataclass, replace
import json
import re
import time
from uuid import uuid4

from .adapters.manifest import LocalModels, model_id
from .chat import ChatTemplate
from .decoding import TokenGraph
from .distribution import Filters
from .errors import (InvalidModel, InvalidRequest, NotFound, ResourceLimit,
                     boolean, check, identifier, integer, number, tokens)
from .guided import GuideCache
from .requests import Request
from .sampling import Sampling
from .stream_text import stop_strings
from .tokenizer import Tokenizer, text


def _no_duplicate(pairs):
    result = {}
    for key, val in pairs:
        check(key not in result, "duplicate JSON key")
        result[key] = val
    return result


def _not_finite(_):
    raise InvalidRequest("nonfinite JSON number")


def _parse_float(value):
    return number(float(value), "JSON number")


def read_json(data):
    check(isinstance(data, bytes), "expected a JSON byte string")
    try:
        raw = json.loads(data.decode("utf-8"), object_pairs_hook=_no_duplicate,
                         parse_float=_parse_float, parse_constant=_not_finite)
    except InvalidRequest:
        raise
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise InvalidRequest("invalid UTF-8 JSON body") from exc
    check(isinstance(raw, dict), "expected a JSON object")
    return raw


def encode_json(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def _object(value, allowed, name):
    check(isinstance(value, dict), f"expected an object for {name}")
    unknown = value.keys() - allowed
    if unknown:
        key = next(iter(unknown))
        if not isinstance(key, str) or not key.isascii() or not key.isprintable() or len(key) > 64:
            key = "(invalid key)"
        raise InvalidRequest(f"unsupported {name} field {key}")
    return {key: item for key, item in value.items() if item is not None}


def _bias(data, codec):
    check(isinstance(data, dict) and len(data) <= 8192, "expected a bounded logit_bias object")
    result = {}
    for label, value in data.items():
        check(isinstance(label, str) and re.fullmatch(r"0|[1-9][0-9]{0,9}", label),
              "logit bias keys must be canonical token IDs")
        token = codec.token_id(int(label))
        result[token] = number(value, "logit bias", -100, 100)
    return result


def _seed(value):
    if value is None:
        return uuid4().int & ((1 << 64) - 1)
    return integer(value, "seed", -(1 << 63), (1 << 64) - 1) % (1 << 64)


def _logprobs(raw, chat):
    if chat:
        want = boolean(raw.get("logprobs", False), "logprobs")
        check(want or "top_logprobs" not in raw, "top_logprobs requires logprobs")
        return want, integer(raw.get("top_logprobs", 0), "top_logprobs", 0, 20)
    if "logprobs" in raw:
        return True, integer(raw["logprobs"], "logprobs", 0, 5)
    return False, 0


def _streaming(raw):
    enabled = boolean(raw.get("stream", False), "stream")
    opts = _object(raw.get("stream_options", {}), {"include_usage"}, "stream_options")
    check(enabled or "stream_options" not in raw, "stream_options requires stream")
    return enabled, boolean(opts.get("include_usage", False), "include_usage")


@dataclass(frozen=True, slots=True)
class ApiLimits:
    max_tokens: int = 4096
    default_tokens: int = 16
    prompts: int = 8
    choices: int = 16
    total_tokens: int = 1 << 16
    score_entries: int = 1 << 18
    input_bytes: int = 1 << 20
    output_bytes: int = 1 << 24
    timeout: float = 300.

    def __post_init__(self):
        for key, maximum in (("max_tokens", 1 << 24), ("default_tokens", 1 << 24),
                             ("prompts", 1024), ("choices", 1024), ("total_tokens", 1 << 28),
                             ("score_entries", 1 << 24), ("input_bytes", 1 << 24),
                             ("output_bytes", 1 << 30)):
            object.__setattr__(self, key, integer(getattr(self, key), key, 1, maximum))
        check(self.default_tokens <= self.max_tokens, "default exceeds output token limit")
        object.__setattr__(self, "timeout", number(self.timeout, "request timeout", .001, 86400.))


@dataclass(frozen=True, slots=True)
class Prompt:
    ids: tuple[int, ...]
    echo: str
    eos: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Completion:
    id: str
    created: int
    model: str
    chat: bool
    streaming: bool
    include_usage: bool
    logprobs: bool
    prompts: tuple[Prompt, ...]
    samples: int
    jobs: tuple[Request, ...]
    stops: tuple[str, ...]
    timeout: float

    @property
    def object_type(self):
        return "chat.completion" if self.chat else "text_completion"

    def base(self, *, chunk=False):
        kind = self.object_type
        if self.chat and chunk:
            kind += ".chunk"
        return {"id": self.id, "object": kind, "created": self.created, "model": self.model}


_STANDARD = {"model", "temperature", "top_p", "seed", "n", "max_tokens", "logit_bias",
             "stream", "stream_options", "presence_penalty", "frequency_penalty", "stop",
             "user", "logprobs"}
_EXTENSION = {"top_k", "min_p", "min_tokens", "repetition_penalty", "no_repeat_ngram_size", "guided_json",
              "stop_token_ids", "allowed_token_ids", "guided_choice", "guided_regex", "priority", "timeout"}
_CHAT = _STANDARD | _EXTENSION | {"messages", "max_completion_tokens", "top_logprobs", "response_format"}
_TEXT = _STANDARD | _EXTENSION | {"prompt", "echo"}


def _response_schema(raw):
    if "response_format" not in raw or raw["response_format"] == {"type": "text"}:
        return None
    response = _object(raw["response_format"], {"type", "json_schema"}, "response_format")
    check(response.get("type") == "json_schema", "unsupported response format")
    descriptor = response.get("json_schema")
    spec = _object(descriptor, {"name", "description", "schema", "strict"}, "json_schema")
    name = spec.get("name")
    check(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name), "invalid JSON schema name")
    if "description" in spec:
        text(spec["description"], "schema description", maximum=8192, empty=True)
    check(descriptor.get("strict", True) is True, "only strict JSON schema output is supported")
    check(isinstance(spec.get("schema"), dict), "missing JSON schema")
    return spec["schema"]


class Endpoint:
    """Construct job groups for a base decoder and its installed adapter aliases."""

    def __init__(self, name, codec, context, *, chat=None, bos=False, limits=ApiLimits(),
                 namespace="default", created=None, models=None, guides=None):
        check(isinstance(codec, Tokenizer), "expected a tokenizer")
        check(isinstance(limits, ApiLimits), "invalid API limits")
        check(chat is None or isinstance(chat, ChatTemplate) and chat.tokenizer is codec,
              "chat template and tokenizer disagree", InvalidModel)
        self.name = model_id(name)
        check(models is None or isinstance(models, LocalModels) and models.base == self.name,
              "adapter catalog base mismatch", InvalidModel)
        self.models = models
        check(guides is None or isinstance(guides, GuideCache) and guides.codec is codec,
              "guide cache and endpoint must share a tokenizer", InvalidModel)
        self.guides = GuideCache(codec) if guides is None else guides
        self.namespace = identifier(namespace, "cache namespace")
        self.context = integer(context, "model context", 1, 1 << 24)
        self.codec = codec
        self.chat = chat
        self.bos = boolean(bos, "prepend BOS")
        check(not self.bos or codec.bos is not None, "no BOS for text prompts", InvalidModel)
        self.limits = limits
        self.created = int(time.time()) if created is None else integer(created, "creation time")
        self._unusable = frozenset(codec.undefined) | codec.control

    def _description(self, name):
        return {"object": "model", "id": name, "created": self.created, "owned_by": "local",
                "max_model_len": self.context}

    def describe(self, name=None):
        name = self.name if name is None else name
        self.require_model(name)
        return self._description(name)

    def list_models(self):
        names = self.models.names() if self.models is not None else (self.name,)
        return {"object": "list", "data": [self._description(name) for name in names]}

    def require_model(self, value):
        if self.models is not None:
            return self.models.resolve(value)
        check(isinstance(value, str), "missing model ID")
        check(value == self.name, "unknown model", NotFound)
        return None

    def _prompts(self, raw, chat, scores):
        if chat:
            check(self.chat is not None, "this endpoint has no chat template")
            result = self.chat.encode(raw.get("messages"), limit=self.context,
                                      byte_limit=self.limits.input_bytes)
            return (Prompt(result.ids, "", result.eos),)
        echo = boolean(raw.get("echo", False), "echo")
        check(not echo or not scores, "prompt logprobs with echo are unsupported")
        value = raw.get("prompt")
        if isinstance(value, str):
            inputs = [value]
        elif isinstance(value, list) and value:
            if isinstance(value[0], (str, list)):
                check(all(type(v) is type(value[0]) for v in value), "mixed prompt types")
                inputs = value
            else:
                inputs = [value]
        else:
            raise InvalidRequest("expected text or a nonempty token prompt")
        check(len(inputs) <= self.limits.prompts, "too many prompts")
        prompts = []
        total = 0
        for item in inputs:
            if isinstance(item, str):
                value = text(item, "prompt", maximum=self.limits.input_bytes, empty=self.bos)
                ids = self.codec.encode(value, limit=self.context, bos=self.bos)
                check(ids, "empty encoded prompt")
                returned = value if echo else ""
            else:
                ids = self.codec.check_prompt(item, limit=self.context)
                returned = self.codec.decode(ids) if echo else ""
            total += len(ids)
            check(total <= self.limits.total_tokens, "prompt budget exceeded", ResourceLimit)
            prompts.append(Prompt(ids, returned, self.codec.eos))
        return tuple(prompts)

    def _sampling(self, raw, prompts, maximum, alternatives):
        filters = Filters(temperature=number(raw.get("temperature", 1.), "temperature", 0, 2),
                          top_k=raw.get("top_k", 0), top_p=raw.get("top_p", 1.), min_p=raw.get("min_p", 0))
        eos = set(prompts[0].eos)
        if "stop_token_ids" in raw:
            for token in tokens(raw["stop_token_ids"], self.codec.vocab, limit=256, name="stop token IDs"):
                eos.add(self.codec.token_id(token))
        blocked = self._unusable.difference(eos)
        allowed = None
        if "allowed_token_ids" in raw:
            allowed = tokens(raw["allowed_token_ids"], self.codec.vocab, limit=65536, name="allowed IDs")
            check(blocked.isdisjoint(allowed), "cannot allow control or undefined tokens")
        check(len(blocked) < self.codec.vocab, "model has no output alphabet", InvalidModel)
        return Sampling(
            max_tokens=maximum, min_tokens=raw.get("min_tokens", 0), seed=_seed(raw.get("seed")),
            filters=filters, repetition_penalty=raw.get("repetition_penalty", 1.),
            presence_penalty=raw.get("presence_penalty", 0.),
            frequency_penalty=raw.get("frequency_penalty", 0.),
            no_repeat_ngram=raw.get("no_repeat_ngram_size", 0),
            bias=_bias(raw.get("logit_bias", {}), self.codec),
            eos=tuple(eos), allowed=allowed, blocked=blocked, top_logprobs=alternatives,
        )

    def _grammar(self, raw, sampling, stops):
        constraints = {"guided_choice", "guided_regex", "guided_json"} & raw.keys()
        check(len(constraints) <= 1, "choose just one output constraint")
        if "guided_json" in raw:
            check(not stops and not raw.get("echo"), "JSON guidance excludes stop strings and prompt echo")
            return self.guides.json(raw["guided_json"], sampling)
        if "guided_regex" in raw:
            check(not stops, "guided_regex cannot be combined with stop strings")
            return self.guides.regex(raw["guided_regex"], sampling)
        if "guided_choice" not in raw:
            return None
        values = raw["guided_choice"]
        check(isinstance(values, list) and 1 <= len(values) <= 1024, "expected guided choice strings")
        check(not stops and sampling.eos and sampling.allowed is None and not sampling.no_repeat_ngram,
              "guided choices require EOS and no competing decoding constraints")
        encoded = []
        total = 0
        for value in values:
            value = text(value, "guided choice", maximum=self.limits.input_bytes)
            ids = self.codec.encode(value, limit=sampling.max_tokens)
            check(ids and self.codec.decode(ids) == value, "guided choice must round trip")
            check(set(ids).isdisjoint(self._unusable) and set(ids).isdisjoint(sampling.eos),
                  "guided choice contains control tokens")
            check(len(ids) >= sampling.min_tokens, "guided choice shorter than min_tokens")
            total += len(ids)
            check(total <= 65535, "too many guided choice tokens")
            encoded.append(ids)
        return TokenGraph.choices(encoded, self.codec.vocab)

    def plan(self, body, *, chat=False):
        chat = boolean(chat, "chat")
        raw = _object(body, _CHAT if chat else _TEXT, "completion")
        adapter = self.require_model(raw.get("model"))
        if "user" in raw:
            text(raw["user"], "user", maximum=256)
        schema = _response_schema(raw)
        if schema is not None:
            check("guided_json" not in raw, "specify just one JSON schema")
            raw["guided_json"] = schema
        stream, include = _streaming(raw)
        scores, alternatives = _logprobs(raw, chat)
        check("max_tokens" not in raw or "max_completion_tokens" not in raw,
              "specify only one output token limit")
        default = self.limits.default_tokens
        length = raw.get("max_tokens", raw.get("max_completion_tokens", default))
        maximum = integer(length, "max_tokens", 1, self.limits.max_tokens)
        n = integer(raw.get("n", 1), "n", 1, self.limits.choices)
        prompts = self._prompts(raw, chat, scores)
        count = n * len(prompts)
        check(count <= self.limits.choices, "too many requested choices")
        check(all(len(p.ids) + maximum - 1 <= self.context for p in prompts),
              "requested generation exceeds the context window")
        cost = sum((len(p.ids) + maximum) * n for p in prompts)
        check(cost <= self.limits.total_tokens, "combined token budget exceeded", ResourceLimit)
        if scores:
            check(count * maximum * (alternatives + 1) <= self.limits.score_entries,
                  "combined score budget exceeded", ResourceLimit)
        timeout = number(raw.get("timeout", self.limits.timeout), "timeout", .001, self.limits.timeout)
        stops = stop_strings(raw.get("stop"))
        sampling = self._sampling(raw, prompts, maximum, alternatives)
        grammar = self._grammar(raw, sampling, stops)
        priority = integer(raw.get("priority", 0), "priority", -16, 16)
        label = ("chatcmpl-" if chat else "cmpl-") + uuid4().hex
        jobs = []
        for i in range(count):
            prompt = prompts[i // n]
            options = replace(sampling, seed=(sampling.seed + i) % (1 << 64)) if i else sampling
            jobs.append(Request(f"{label}-{i}", prompt.ids, options, namespace=self.namespace,
                                priority=priority, timeout=timeout, grammar=grammar, adapter=adapter))
        return Completion(label, int(time.time()), raw["model"], chat, stream, include,
                          scores, prompts, n, tuple(jobs), stops, timeout)

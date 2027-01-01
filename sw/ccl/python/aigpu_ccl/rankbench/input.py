# SPDX-License-Identifier: Apache-2.0
"""Strict JSON settings and line-oriented, bounded chronological input."""

from __future__ import annotations

from dataclasses import asdict, fields
import json
import math
from pathlib import Path

from .. import owner, ranker, sparse
from .._util import instance
from ..checkpoint import Encoding
from .settings import Limits, MAX_PHASES, METHODS, Model, Phase, Scoring, Study

MAX_STUDY = 256 << 10
MAX_LINE = 1 << 20


def _object(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"duplicate JSON member {key!r}")
        result[key] = value
    return result


def _float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("expected finite JSON numbers")
    return value


def decode(data):
    """Read a UTF-8 JSON object. Duplicate keys and non-finite values are invalid."""
    if isinstance(data, bytes):
        data = data.decode("utf-8")
    try:
        value = json.loads(instance(data, str, "JSON text"), object_pairs_hook=_object,
                           parse_float=_float, parse_constant=_float)
    except RecursionError as error:
        raise ValueError("excessive nesting in JSON") from error
    if type(value) is not dict:
        raise ValueError("expected a JSON object")
    return value


def encode(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def read(path, limit):
    with Path(path).open("rb") as source:
        data = source.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"input exceeds {limit} bytes")
    return data


def _mapping(data, cls, extra=()):
    if type(data) is not dict:
        raise TypeError(f"{cls.__name__} requires an object")
    unexpected = data.keys() - {field.name for field in fields(cls)} - set(extra)
    if unexpected:
        raise ValueError(f"unknown {cls.__name__} member {sorted(unexpected)[0]!r}")
    return data.copy()


def _objective(data):
    params = _mapping(data, ranker.Options)
    context = params.pop("context", {})
    return ranker.Options(context=ranker.Context(**_mapping(context, ranker.Context)), **params)


def _optimizer(data):
    params = _mapping(data, sparse.Policy, ("name",))
    name = params.pop("name", "AdaGrad")
    if type(name) is not str or name not in METHODS:
        raise ValueError(f"unknown training method {name!r}")
    method = METHODS[name]
    rule = method(**_mapping(params.pop("method", {}), method))
    schedule = sparse.Schedule(**_mapping(params.pop("schedule", {}), sparse.Schedule))
    return sparse.Policy(rule, schedule=schedule, **params)


def _phase(data):
    params = _mapping(data, Phase)
    if "scoring" not in params:
        return Phase(**params)
    options = _mapping(params.pop("scoring"), Scoring)
    if "limits" in options:
        limits = _mapping(options["limits"], owner.Limits)
        if options.get("backend") == "host":
            limits.setdefault("device_bytes", 0)
        options["limits"] = owner.Limits(**limits)
    return Phase(**params, scoring=Scoring(**options))


def parse(text):
    """Parse an experiment. Omitted optional fields inherit dataclass defaults."""
    if isinstance(text, str):
        text = text.encode("utf-8")
    if len(instance(text, bytes, "study data")) > MAX_STUDY:
        raise ValueError("experiment configuration exceeds the byte limit")
    options = _mapping(decode(text), Study)
    if "model" not in options or "phases" not in options:
        raise ValueError("an experiment needs a model and phases")
    phases = options.pop("phases")
    if type(phases) is not list or not 1 <= len(phases) <= MAX_PHASES:
        raise ValueError(f"expected a list of 1 to {MAX_PHASES} phases")
    stages = tuple(_phase(item) for item in phases)
    model = Model(**_mapping(options.pop("model"), Model))
    objective = _objective(options.pop("objective", {}))
    optimizer = _optimizer(options.pop("optimizer", {}))
    encoding = Encoding(**_mapping(options.pop("encoding", {}), Encoding))
    limits = Limits(**_mapping(options.pop("limits", {}), Limits))
    return Study(model, stages, objective, optimizer, encoding=encoding, limits=limits, **options)


def record(study):
    """Return the fully expanded, portable experiment dictionary."""
    values = asdict(instance(study, Study, "experiment"))
    values["optimizer"]["name"] = type(study.optimizer.method).__name__
    for phase in values["phases"]:
        if phase["scoring"] is None:
            del phase["scoring"]
    return values


def serialize(study):
    text = encode(record(study))
    if len(text) > MAX_STUDY:
        raise ValueError("expanded experiment exceeds the byte limit")
    return text


def load(path):
    return parse(read(path, MAX_STUDY))


def _line(data, number):
    tokens = data.split()
    if not tokens:
        raise ValueError(f"line {number} has no events")
    for token in tokens:
        if len(token) > 10 or not token.isdigit():
            raise ValueError(f"line {number} requires unsigned decimal item IDs")
        yield int(token)


def _lines(source):
    number = 0
    while True:
        data = source.readline(MAX_LINE + 1)
        if not data:
            break
        number += 1
        if len(data) > MAX_LINE:
            raise ValueError(f"session {number} exceeds {MAX_LINE} bytes")
        yield _line(data, number)


def sessions(study, path):
    """Read one nonempty ASCII session per line, preserving duplicates and input order."""
    model = instance(study, Study, "experiment").model
    with Path(path).open("rb") as source:
        return ranker.Sessions.from_sequences(_lines(source), model.rows, minimum=model.minimum,
                                              holdout=model.holdout, max_bytes=study.limits.corpus_bytes)

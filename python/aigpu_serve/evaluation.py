# SPDX-License-Identifier: Apache-2.0
"""Bounded JSONL evaluation, candidate reranking and per-document scores."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass
import math
from pathlib import Path
import sys

from .errors import InvalidRequest, ResourceLimit, boolean, check, identifier, integer, number, tokens
from .protocol import encode_json, read_json
from .scoring import Accumulator, rank, score_tokens
from .tokenizer import text


def finite_json(value):
    """Render extended-real scores without emitting nonstandard JSON numbers."""
    if isinstance(value, float) and not math.isfinite(value):
        if math.isnan(value):
            raise InvalidRequest("result contains NaN")
        return "-Infinity" if value < 0 else "Infinity"
    if isinstance(value, dict):
        return {key: finite_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [finite_json(item) for item in value]
    return value


def emit(value, *, output=None):
    stream = sys.stdout if output is None else output
    stream.write(encode_json(finite_json(value)).decode("utf-8") + "\n")
    stream.flush()


@contextmanager
def binary_input(path):
    if str(path) == "-":
        yield sys.stdin.buffer
    else:
        path = Path(path)
        check(path.is_file(), "expected a regular JSONL file or '-'")
        with path.open("rb") as stream:
            yield stream


def input_rows(path, *, line_bytes=1 << 20, max_rows=None):
    limit = integer(line_bytes, "record limit", 1, 1 << 28)
    if max_rows is not None:
        max_rows = integer(max_rows, "row count limit", 1)
    count = index = 0
    with binary_input(path) as stream:
        while max_rows is None or count < max_rows:
            data = stream.readline(limit + 2)
            if not data:
                break
            index += 1
            if data.endswith(b"\n"):
                data = data[:-1]
                if data.endswith(b"\r"):
                    data = data[:-1]
            check(len(data) <= limit, f"record {index} too long", ResourceLimit)
            if not data.strip():
                continue
            try:
                value = read_json(data)
            except InvalidRequest as exc:
                raise InvalidRequest(f"invalid JSONL document on line {index}: {exc}") from exc
            count += 1
            yield index, value
    check(count, "empty JSONL input")


@dataclass(frozen=True, slots=True)
class Evaluation:
    chunk: int = 128
    stride: int | None = None
    top: int = 0
    length_penalty: float = 0.
    cache_bytes: int = 1 << 28
    token_limit: int = 1 << 20
    example_tokens: int = 0
    bos: bool = False

    def __post_init__(self):
        for name, lo, hi in (("chunk", 1, 1 << 20), ("top", 0, 256),
                             ("cache_bytes", 1, 1 << 50), ("token_limit", 1, 1 << 24),
                             ("example_tokens", 0, 65536)):
            object.__setattr__(self, name, integer(getattr(self, name), name, lo, hi))
        if self.stride is not None:
            object.__setattr__(self, "stride", integer(self.stride, "stride", 1, 1 << 30))
        object.__setattr__(self, "length_penalty", number(self.length_penalty, "length penalty", 0., 8.))
        boolean(self.bos, "insert BOS")
        check(self.example_tokens * (1 + self.top) <= 1 << 20, "example logprob budget exceeded")


class Evaluator:
    """Measure independent document likelihood and shared-prefix alternatives."""

    def __init__(self, model, *, codec=None, options=Evaluation()):
        check(codec is None or codec.vocab == model.vocab, "tokenizer vocabulary mismatch")
        check(isinstance(options, Evaluation), "invalid evaluation options")
        if options.bos:
            check(model.config.bos is not None, "model does not define BOS")
            check(codec is None or codec.bos == model.config.bos, "tokenizer BOS mismatch")
        self.model = model
        self.codec = codec
        self.options = options

    def sequence(self, value, *, prefix=False):
        """Encode text or validate IDs, optionally inserting the configured BOS."""
        insert = self.options.bos and prefix
        limit = self.options.token_limit
        if isinstance(value, str):
            check(self.codec is not None, "text evaluation requires a tokenizer")
            result = self.codec.encode(text(value, "input", maximum=1 << 24), limit=limit, bos=insert)
        else:
            check(isinstance(value, (list, tuple)), "expected text or token IDs")
            if self.codec is not None:
                result = self.codec.check_prompt(value, limit=limit)
            else:
                result = tokens(value, self.model.vocab, limit=limit)
            if insert:
                check(len(result) < limit, "no space for BOS")
                result = (self.model.config.bos,) + result
        check(result, "empty encoded input")
        return result

    def document(self, value, *, prefix=1):
        opts = self.options
        seq = self.sequence(value, prefix=True)
        prefix = integer(prefix, "score prefix", 1, len(seq))
        check(prefix < len(seq), "document contains no scoreable targets")
        acc = Accumulator()
        samples = []
        for score in score_tokens(self.model, seq, prefix=prefix, stride=opts.stride, chunk=opts.chunk,
                                  top=opts.top, token_limit=opts.token_limit, byte_limit=opts.cache_bytes):
            acc.observe(score)
            if len(samples) < opts.example_tokens:
                samples.append(asdict(score))
        return acc.summary(), samples

    def choices(self, prompt, candidates):
        opts = self.options
        check(isinstance(candidates, (list, tuple)) and 1 <= len(candidates) <= 1024,
              "expected up to 1024 alternatives")
        root = self.sequence(prompt, prefix=True)
        more = (self.sequence(item) for item in candidates)
        result = rank(self.model, root, more, length_penalty=opts.length_penalty, chunk=opts.chunk,
                      byte_limit=opts.cache_bytes, token_limit=opts.token_limit)
        return {"winner": result.best.index,
                "prefix_tokens": result.prefix,
                "forwarded_tokens": result.forwarded,
                "cloned_pages": result.copied_pages,
                "peak_pages": result.peak_pages,
                "choices": [{"index": item.index, "score": item.score, **item.summary.as_record()}
                            for item in result.items]}

    def corpus(self, rows):
        """Yield one bounded result per input record and a micro-averaged summary."""
        totals = Accumulator()
        documents = questions = labelled = correct = 0
        for index, row in rows:
            check(isinstance(row, dict), "expected a JSON object")
            name = identifier(row.get("id", str(index)), "example ID")
            if "document" in row:
                check(row.keys() <= {"id", "document", "prefix"}, "unknown document field")
                summary, examples = self.document(row["document"], prefix=row.get("prefix", 1))
                totals.merge(summary)
                documents += 1
                yield {"kind": "document", "id": name, "line": index,
                       **summary.as_record(), "examples": examples}
            elif "choices" in row:
                check("prompt" in row and row.keys() <= {"id", "prompt", "choices", "answer"},
                      "expected a prompt and choices")
                result = self.choices(row["prompt"], row["choices"])
                questions += 1
                if "answer" in row:
                    target = integer(row["answer"], "answer", 0, len(row["choices"]) - 1)
                    result["correct"] = result["winner"] == target
                    labelled += 1
                    correct += int(result["correct"])
                yield {"kind": "ranking", "id": name, "line": index, **result}
            else:
                raise InvalidRequest(f"expected a document or ranked choices on line {index}")
        check(documents or questions, "no evaluation inputs")
        yield {"kind": "summary", "documents": documents, "questions": questions,
               "labelled": labelled, "correct": correct,
               "accuracy": correct / labelled if labelled else None, **totals.summary().as_record()}

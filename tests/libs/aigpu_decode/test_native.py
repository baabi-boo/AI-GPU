# SPDX-License-Identifier: Apache-2.0
"""Independent path enumeration with acoustic rescoring and per-frame beam pruning."""

import ctypes as c
from itertools import product
import math
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference_emission import F32, Indexed, U32, case, collapse, transform
from reference_sequence import close
from reference_spatial import uniform

LOGITS, SUPPLIED = range(2)
GREEDY, PREFIX, FORCED = range(3)
BIAS, TRANSITION, WINDOWS, TIMES, MISSING = 1, 2, 4, 8, 16
NAMES = ("scores", "input_lengths", "bias", "transition", "targets", "target_lengths",
         "first", "stop", "counts", "lengths", "labels", "rank_scores", "alignment",
         "frame_scores", "starts", "stops", "viterbi", "likelihood")
INTEGER = frozenset(NAMES) - {"scores", "bias", "transition", "rank_scores", "frame_scores",
                              "viterbi", "likelihood"}


class Shape(c.Structure):
    _fields_ = [(name, U32) for name in (
        "batches", "tokens", "classes", "targets", "blank", "kind", "method", "flags",
        "beam", "paths", "top", "stride",
    )] + [(name, F32) for name in ("scale", "cap", "bonus", "threshold")]

    def outputs(self):
        n = self.paths*self.batches
        m = self.tokens*n
        result = dict(counts=self.batches, lengths=n, labels=m, rank_scores=n)
        if self.flags & TIMES:
            result.update(alignment=m, frame_scores=m, starts=m, stops=m, viterbi=n, likelihood=n)
        return result


class Sizes(c.Structure):
    _fields_ = [(name, c.c_uint64) for name in (
        "score_elements", "target_elements", "row_elements", "path_elements", "trie_nodes",
        "states", "checkpoint_rows", "search_bytes", "candidate_bytes", "traceback_bytes",
        "workspace_bytes", "staging_bytes", "device_bytes",
    )]


def rows(shape, args, batch):
    for time in range(args["input_lengths"][batch]):
        pos = (batch*shape.tokens+time)*shape.classes
        scores = args["scores"][pos:pos+shape.classes]
        if shape.kind == SUPPLIED:
            yield scores
        else:
            bias = args.get("bias", [0.]*shape.classes)
            yield transform(scores, bias, shape.scale, shape.cap)[0]


def mass(paths):
    peak = max(paths.values())
    return peak + math.log(math.fsum(math.exp(v-peak) for v in paths.values()))


def prefixes(s, args, emissions):
    # Keep complete paths. No trie, dynamic programming or blank-state
    # factorization is shared with the native implementation.
    active = [((), {(): 0.})]
    for scores in emissions:
        classes = [c for c in range(s.classes) if c != s.blank]
        choices = set(sorted(classes, key=lambda i: -scores[i])[:s.top or len(classes)])
        expanded = {}
        for text, paths in active:
            for prior, value in paths.items():
                for i, score in enumerate(scores):
                    path = prior + (i,)
                    labels = tuple(collapse(path, s.blank)[0])
                    if len(labels) > len(text):
                        if i not in choices:
                            continue
                        score += s.bonus
                        if "transition" in args:
                            last = text[-1] if text else s.blank
                            score += args["transition"][last*s.classes+i]
                    expanded.setdefault(labels, {})[path] = score + value
        active = sorted(expanded.items(), key=lambda item: -mass(item[1]))[:s.beam]
        if s.threshold:
            best = mass(active[0][1])
            active = [(a, p) for a, p in active if best - mass(p) <= s.threshold]
    return [(list(labels), mass(paths)) for labels, paths in active[:s.paths]]


def all_paths(s, args, batch, emissions):
    grouped = {}
    for path in product(range(s.classes), repeat=len(emissions)):
        text, spans = collapse(path, s.blank)
        if s.flags & WINDOWS:
            if len(text) != args["target_lengths"][batch]:
                continue
            base = batch*s.targets
            if any(a < args["first"][base+i] or b > args["stop"][base+i]
                   for i, (a, b) in enumerate(spans)):
                continue
        score = math.fsum(emissions[t][i] for t, i in enumerate(path))
        grouped.setdefault(tuple(text), {})[path] = score
    return grouped


def check(api, s, args, workers=7):
    info = api.plan(s)
    case.assertEqual(info.row_elements, s.batches*s.paths)
    case.assertEqual(info.path_elements, info.row_elements*s.tokens)
    case.assertEqual(info.score_elements, len(args["scores"]))
    case.assertEqual(info.target_elements, len(args.get("targets", ())))
    case.assertEqual(info.workspace_bytes, info.search_bytes + info.candidate_bytes + info.traceback_bytes)
    result = api.evaluate(s, args, s.outputs(), workers)
    for b in range(s.batches):
        emissions = list(rows(s, args, b))
        grouped = all_paths(s, args, b, emissions)
        if s.method == GREEDY:
            path = tuple(max(range(s.classes), key=row.__getitem__) for row in emissions)
            text, _ = collapse(path, s.blank)
            ranked = [(text, grouped[tuple(text)][path])]
        elif s.method == PREFIX:
            ranked = prefixes(s, args, emissions)
        else:
            text = args["targets"][b*s.targets:b*s.targets + args["target_lengths"][b]]
            matches = grouped.get(tuple(text))
            ranked = [(text, max(matches.values()))] if matches else []
            case.assertTrue(ranked or s.flags & MISSING)
        case.assertEqual(result["counts"][b], len(ranked))
        for i in range(s.paths):
            index = b*s.paths+i
            text, score = ranked[i] if i < len(ranked) else ([], 0.)
            case.assertEqual(result["lengths"][index], len(text))
            close([result["rank_scores"][index]], [score], "rank")
            interval = slice(index*s.tokens, (index+1)*s.tokens)
            case.assertEqual(result["labels"][interval], text+[s.blank]*(s.tokens-len(text)))
            if not s.flags & TIMES:
                continue
            path = []
            frame = []
            runs = []
            total = best = 0.
            if i < len(ranked):
                paths = grouped[tuple(text)]
                best = max(paths.values())
                total = mass(paths)
                path = result["alignment"][interval][:len(emissions)]
                collapsed, runs = collapse(path, s.blank)
                case.assertEqual(collapsed, text)
                case.assertAlmostEqual(paths[tuple(path)], best, places=9)
                frame = [emissions[t][j] for t, j in enumerate(path)]
            case.assertEqual(result["alignment"][interval], path+[s.blank]*(s.tokens-len(path)))
            close(result["frame_scores"][interval], frame+[0.]*(s.tokens-len(frame)), "frame")
            close([result["viterbi"][index], result["likelihood"][index]], [best, total], "alignment")
            for k, key in enumerate(("starts", "stops")):
                indices = [pair[k] for pair in runs] + [0]*(s.tokens-len(runs))
                case.assertEqual(result[key][interval], indices)
    return result


def directed(api):
    gen = random.Random(214)
    s = Shape(1, 3, 3, 0, 1, LOGITS, PREFIX, BIAS | TRANSITION | TIMES, 4, 2, 2, 2,
              .875, 1.5, .0625, 4.)
    args = dict(scores=uniform(gen, 9), input_lengths=[3], bias=uniform(gen, 3),
                transition=uniform(gen, 9))
    check(api, s, args)

    s = Shape(2, 4, 3, 2, 2, SUPPLIED, FORCED, WINDOWS | TIMES | MISSING,
              0, 1, 0, 3, 1, 0, 0, 0)
    args = dict(scores=[-abs(x) for x in uniform(gen, 24)], input_lengths=[4, 2],
                targets=[0, 0, 1, 0xffffffff], target_lengths=[2, 1],
                first=[0, 2, 1, 0xffffffff], stop=[2, 4, 1, 0xffffffff])
    check(api, s, args)
    s.flags &= ~MISSING
    api.evaluate(s, args, s.outputs(), reject=True)
    s = Shape(1, 3, 2, 0, 1, SUPPLIED, GREEDY, 0, 0, 1, 0, 0, 1, 0, 0, 0)
    check(api, s, {"scores": [-1, -2, -2, -1, -1, -3], "input_lengths": [3]})


def random_search(api):
    gen = random.Random(7718)
    for i in range(120):
        b, t, v = 2, 5, gen.randint(2, 4)
        method, kind = i % 3, i % 2
        s = Shape(b, t, v, 0, gen.randrange(v), kind, method, TIMES, 0, 1, 0, gen.randint(1, t),
                  1, 0, 0, 0)
        args = dict(scores=uniform(gen, b*t*v), input_lengths=[t, gen.randint(0, t)])
        if kind == SUPPLIED:
            args["scores"] = [-abs(x) for x in args["scores"]]
        else:
            s.scale = .875
            s.cap = gen.choice((0., .75))
            s.flags |= BIAS
            args["bias"] = uniform(gen, v)
        if method == PREFIX:
            s.beam = gen.randint(1, 8)
            s.paths = gen.randint(1, s.beam)
            s.bonus = gen.choice((-.25, 0, .125))
            s.threshold = gen.choice((0., .125, 2.))
            s.top = gen.randrange(v)
            if gen.randint(0, 1):
                s.flags |= TRANSITION
                args["transition"] = uniform(gen, v*v)
        if method == FORCED:
            s.flags |= WINDOWS | MISSING
            s.targets = 6
            labels = [j for j in range(v) if j != s.blank]
            args.update(targets=[gen.choice(labels) for _ in range(b*s.targets)],
                        target_lengths=[gen.randint(0, 6) for _ in range(b)], first=[], stop=[])
            for j in range(b):
                n = args["input_lengths"][j]
                for _ in range(s.targets):
                    start = gen.randint(0, n)
                    args["first"].append(start)
                    args["stop"].append(gen.randint(start, n))
        out = check(api, s, args)
        s.stride = 1
        case.assertEqual(check(api, s, args, workers=1), out)
        if method != FORCED:
            s.stride = 0
            s.flags &= ~TIMES
            plain = check(api, s, args)
            case.assertEqual(plain, {key: out[key] for key in plain})


def stress(api):
    gen = random.Random(5027)
    s = Shape(1, 5, 3, 0, 1, LOGITS, PREFIX, TIMES, 200, 55, 0, 3, 1, 0, 0, 0)
    args = dict(scores=uniform(gen, 15), input_lengths=[5])
    result = check(api, s, args)
    n = result["counts"][0]
    case.assertAlmostEqual(sum(math.exp(x) for x in result["rank_scores"][:n]), 1., places=6)
    close(result["rank_scores"], result["likelihood"], "unpruned likelihood")
    s.paths = 2
    s.tokens = 128
    s.beam = 12
    s.stride = 12
    args = dict(scores=uniform(gen, 128*3), input_lengths=[128])
    compact = api.evaluate(s, args, s.outputs())
    memory = api.plan(s).traceback_bytes
    s.stride = 1
    case.assertGreater(api.plan(s).traceback_bytes, memory*4)
    case.assertEqual(compact, api.evaluate(s, args, s.outputs()))
    for i in range(2):
        start = i*128
        raw = compact["alignment"][start:start+128]
        expected, _ = collapse(raw, s.blank)
        case.assertEqual(expected, compact["labels"][start:start+compact["lengths"][i]])


def main(path, image=None):
    with Indexed(path, "aigpu_decode", Shape, Sizes, NAMES, INTEGER, image) as api:
        directed(api)
        if not image:
            random_search(api)
            stress(api)
    print("CTC prefix pruning, greedy paths, Viterbi timestamps and forced rollback passed",
          "RV64" if image else "host")


if __name__ == "__main__":
    main(*sys.argv[1:])

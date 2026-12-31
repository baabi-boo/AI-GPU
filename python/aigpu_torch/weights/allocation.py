# SPDX-License-Identifier: Apache-2.0
"""Measured format selection under an exact model-wide packed image budget."""

from __future__ import annotations

from dataclasses import dataclass
import math

from torch import nn

from ..kernels.execution import check, integer
from ..kernels.session import ResourceError
from ..nn.base import boolean
from .calibration import Profile, _layers
from .image import Error, Format, Image, pack
from .linear import Linear


@dataclass(frozen=True, slots=True)
class Candidate:
    """A measured alternative. Error uses the calibration pass's diagonal X.T @ X."""

    name: str
    format: Format
    nbytes: int
    score: float
    digest: str
    error: Error
    ordered: bool

    def __post_init__(self):
        check(type(self.name) is str and type(self.format) is Format, "invalid candidate")
        integer(self.nbytes, "packed candidate bytes", high=(1 << 63) - 1)
        check(type(self.score) in (float, int) and math.isfinite(self.score) and self.score >= 0.,
              "invalid estimated loss")
        boolean(self.ordered, "ordered")


@dataclass(frozen=True, slots=True)
class Frontier:
    """Nondominated combinations ordered by strictly increasing payload."""

    points: tuple[tuple[Candidate, ...], ...]
    transitions: int

    def select(self, budget):
        integer(budget, "image budget", high=(1 << 63) - 1)
        for point in reversed(self.points):
            if _bytes(point) <= budget:
                return point
        raise ResourceError(f"smallest packed model needs {_bytes(self.points[0])} bytes")

    def summary(self):
        return tuple((_bytes(point), _score(point)) for point in self.points)


def _bytes(point):
    return sum(option.nbytes for option in point)


def _score(point):
    return math.fsum(option.score for option in point)


def frontier(candidates, *, budget=None, max_states=50000, max_transitions=2000000):
    """Solve the multiple-choice knapsack exactly using a sparse Pareto frontier.

    Ties prefer less memory, then the first combination visited in cost
    and candidate order. Exceeding a search limit raises a resource error.
    """
    if budget is not None:
        integer(budget, "image budget", high=(1 << 63) - 1)
    integer(max_states, "state budget")
    integer(max_transitions, "transition budget")
    groups = {}
    for item in candidates:
        check(type(item) is Candidate, "invalid candidate")
        groups.setdefault(item.name, []).append(item)
    check(groups, "no quantization candidates")
    remaining = sum(min(v.nbytes for v in group) for group in groups.values())
    if budget is not None and remaining > budget:
        raise ResourceError(f"smallest packed model needs {remaining} bytes, budget {budget}")
    # Every finite binary floating score is a dyadic rational. Align
    # numerators once so a large early layer cannot erase a later
    # improvement while pruning the partial frontier.
    denominator = max(v.score.as_integer_ratio()[1] for group in groups.values() for v in group)
    states = {0: (0, ())}
    work = 0
    for group in groups.values():
        remaining -= min(v.nbytes for v in group)
        best = {}
        penalties = []
        for option in group:
            numerator, unit = option.score.as_integer_ratio()
            penalties.append((option, numerator * (denominator // unit)))
        for cost, (score, prior) in states.items():
            for option, penalty in penalties:
                work += 1
                if work > max_transitions:
                    raise ResourceError("quantization transition budget exceeded")
                total = cost + option.nbytes
                if budget is not None and total + remaining > budget:
                    continue
                point = (*prior, option)
                loss = score + penalty
                old = best.get(total)
                if old is None or loss < old[0]:
                    best[total] = (loss, point)
                    if len(best) > max_states:
                        raise ResourceError("quantization state budget exceeded")
        states = {}
        lowest = math.inf
        for cost in sorted(best):
            loss, point = best[cost]
            if loss < lowest:
                lowest = loss
                states[cost] = (loss, point)
    return Frontier(tuple(point for _, point in states.values()), work)


def _measure(session, name, weight, format, profile, ordered):
    if profile is None:
        factors, order, scale = None, None, 1.
    else:
        factors = profile.importance()
        order = profile.order() if ordered else None
        scale = profile.scale
    result = pack(session, weight, format, importance=factors, order=order)
    image = result.image
    candidate = Candidate(name, format, len(image.data), result.error.weighted_error * scale,
                          image.sha256, result.error, ordered)
    return candidate, image


def _profiles(layers, profiles, ordered):
    boolean(ordered, "ordered")
    if profiles is None:
        check(not ordered, "activation order requires calibration profiles")
        return dict.fromkeys(layers)
    check(set(profiles) == layers.keys(), "calibration profiles must match the selected layers")
    for key, profile in profiles.items():
        check(type(profile) is Profile and profile.width == layers[key].in_features,
              f"invalid calibration profile for {key}")
    return dict(profiles)


def evaluate(session, model, formats, *, profiles=None, ordered=False, names=None):
    """Fit each valid alternative, dropping each large image after scoring it."""
    layers = _layers(model, names)
    samples = _profiles(layers, profiles, ordered)
    formats = tuple(formats)
    check(formats and len(formats) <= 256 and all(type(v) is Format for v in formats),
          "expected one to 256 formats")
    candidates = []
    for name, layer in layers.items():
        unique = set()
        for format in formats:
            if format.outliers > layer.in_features:
                continue
            option, _ = _measure(session, name, layer.weight, format, samples[name], ordered)
            if option.digest not in unique:
                unique.add(option.digest)
                candidates.append(option)
        check(unique, f"no applicable formats for {name}")
    return tuple(candidates)


@dataclass(frozen=True, slots=True)
class Allocation:
    """Selected alternatives and the corresponding materialized portable images."""

    choices: tuple[Candidate, ...]
    images: tuple[Image, ...]

    def __post_init__(self):
        check(self.choices and len(self.images) == len(self.choices), "missing selected images")
        check(len({c.name for c in self.choices}) == len(self.choices), "duplicate projection selection")
        for choice, image in zip(self.choices, self.images, strict=True):
            check(choice.digest == image.sha256 and choice.nbytes == len(image.data),
                  "selected image changed")

    @property
    def nbytes(self):
        return _bytes(self.choices)

    @property
    def score(self):
        return _score(self.choices)

    def records(self):
        return tuple({
            "name": c.name, "bytes": c.nbytes, "digest": c.digest, "score": c.score,
            "encoding": c.format.encoding, "bits": c.format.bits, "ordered": c.ordered,
            "group": image.layout.group, "outliers": c.format.outliers,
            "max_error": c.error.max_error, "clipped_groups": c.error.clipped_groups,
        } for c, image in zip(self.choices, self.images, strict=True))

    def install(self, session, model, **options):
        """Install images at canonical paths, preserving all shared module aliases.

        Build the complete replacement set before editing any child.
        If the model itself is a Linear, return its replacement.
        """
        names = [c.name for c in self.choices]
        layers = _layers(model, names)
        replacements = {}
        for choice, image in zip(self.choices, self.images, strict=True):
            layer = layers[choice.name]
            replacements[layer] = Linear.from_image(session, layer, image, **options)
        if type(model) is nn.Linear:
            return replacements[model]
        slots = []
        for parent in model.modules():
            for name, child in parent._modules.items():
                if type(child) is nn.Linear and child in replacements:
                    slots.append((parent._modules, name, child, replacements[child]))
        check({old for _, _, old, _ in slots} == replacements.keys(), "incomplete module traversal")
        try:
            for children, key, _, new in slots:
                children[key] = new
        except BaseException:
            for children, key, old, _ in slots:
                children[key] = old
            raise
        return model


def materialize(session, model, point, *, profiles=None):
    """Repeat just the winning fits. Reject parameter drift that changes the selected images."""
    choices = tuple(point)
    layers = _layers(model, [v.name for v in choices])
    samples = _profiles(layers, profiles, any(v.ordered for v in choices))
    images = []
    for item in choices:
        layer = layers[item.name]
        observed, image = _measure(session, item.name, layer.weight, item.format,
                                   samples[item.name], item.ordered)
        check(observed == item, f"fit for {item.name} changed after allocation")
        images.append(image)
    return Allocation(choices, tuple(images))


def allocate(session, model, formats, budget, *, names=None, profiles=None, ordered=False,
             max_states=50000, max_transitions=2000000):
    """Fit, select and materialize a calibrated low-bit model without changing the source."""
    candidates = evaluate(session, model, formats, profiles=profiles, ordered=ordered, names=names)
    curve = frontier(candidates, budget=budget, max_states=max_states, max_transitions=max_transitions)
    return materialize(session, model, curve.select(budget), profiles=profiles)

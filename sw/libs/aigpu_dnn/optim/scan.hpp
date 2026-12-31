// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "precision.hpp"
#include "../summary.hpp"

namespace aigpu::dnn::optim {

/// Fixed logical tiles keep reduction order independent of worker
/// count and tensor orientation. Tail tiles are never zero padded.
inline constexpr size_t scan_width = 256;

inline size_t tiles(const Rules& rules) {
  return kernels::ceil_div(rules.cells(), scan_width);
}

struct alignas(8) Partial {
  uint64_t generation = 0;
  uint64_t start = 0;
  uint64_t active = 0;
  uint64_t nonfinite = 0;
  uint64_t clamped = 0;
  uint64_t first_nonfinite = UINT64_MAX;
  Total l1;
  Total squares;
  double maximum = 0;

  void append(size_t index, Sample input) {
    ++active;
    if (input.overflow) {
      ++nonfinite;
      first_nonfinite = kernels::minimum<uint64_t>(first_nonfinite, index);
      return;
    }
    clamped += input.clamped;
    double magnitude = __builtin_fabs(input.value);
    l1.add(magnitude);
    squares.add(magnitude * magnitude);
    maximum = kernels::maximum(maximum, magnitude);
  }

  Status check(const Rules& rules, size_t tile) const {
    if (tile >= tiles(rules) || start != tile * scan_width || generation != rules.generation) {
      return Status::wrong_order;
    }
    size_t count = kernels::minimum(scan_width, rules.cells() - size_t(start));
    if (active > count || nonfinite > active || clamped > active - nonfinite
        || (!rules.shape.max_value && clamped)) {
      return Status::malformed;
    }
    if (nonfinite ? first_nonfinite < start || first_nonfinite >= start + count
                  : first_nonfinite != UINT64_MAX) {
      return Status::malformed;
    }
    if (!l1.valid() || !squares.valid() || !__builtin_isfinite(maximum)
        || maximum < 0 || maximum > 0x1.fffffep127
        || (rules.shape.max_value && maximum > rules.shape.max_value)
        || (clamped && maximum != rules.shape.max_value)
        || (active == nonfinite && maximum != 0)) {
      return Status::malformed;
    }
    double bound = maximum * (active - nonfinite);
    constexpr double allowance = 1.0 + 0x1p-45;
    if (l1.value() < maximum || l1.value() > bound * allowance
        || squares.value() < maximum * maximum || squares.value() > bound * maximum * allowance) {
      return Status::malformed;
    }
    return Status::ok;
  }
};

struct alignas(8) Scan {
  Rules rules;
  Gradient gradient;
  Buffer partials;

  size_t elements() const {
    return rules.cells();
  }

  bool overlaps(Region other) const {
    return rules.table.region().overlaps(other) || gradient.overlaps(other)
        || partials.region().overlaps(other);
  }

  Status check() const {
    Status status = gradient.check(rules);
    if (status == Status::ok) {
      status = records<Partial>(partials, tiles(rules));
    }
    if (status != Status::ok) {
      return status;
    }
    if (partials.region().overlaps(rules.table.region()) || gradient.overlaps(partials.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval interval;
    Status status = kernels::partition(tiles(rules), workers, worker, interval);
    if (status != Status::ok || interval.begin == interval.end) {
      return status;
    }
    Cursor groups;
    status = groups.open(rules);
    if (status != Status::ok) {
      return status;
    }
    Unscale input;
    status = Unscale::open(rules, gradient, input);
    if (status != Status::ok) {
      return status;
    }
    auto records = partials.as<Partial>();
    for (size_t tile = interval.begin; tile < interval.end; ++tile) {
      Partial partial;
      partial.generation = rules.generation;
      partial.start = tile * scan_width;
      size_t stop = kernels::minimum(rules.cells(), size_t(partial.start) + scan_width);
      size_t index = partial.start;
      while (index < stop) {
        status = groups.locate(index);
        if (status != Status::ok) {
          return status;
        }
        Group group = groups.selected();
        size_t end = kernels::minimum(stop, size_t(group.end));
        if (!active(group)) {
          index = end;
          continue;
        }
        for (; index < end; ++index) {
          Sample value;
          status = input.read(index, value);
          if (status != Status::ok) {
            return status;
          }
          partial.append(index, value);
        }
      }
      records[tile] = partial;
      metrics.elements += stop - partial.start;
    }
    return Status::ok;
  }
};

inline double selected_norm(const Configuration& shape, const Summary& summary) {
  if (shape.norm == AIGPU_OPT_L1) {
    return summary.l1;
  }
  if (shape.norm == AIGPU_OPT_INFINITY) {
    return summary.maximum;
  }
  return summary.l2;
}

inline double clip(const Configuration& shape, double norm) {
  double denominator = norm + shape.clip_epsilon;
  return shape.max_norm && denominator > shape.max_norm ? shape.max_norm / denominator : 1;
}

/// The decision persists on device until all parameter and state
/// destinations are complete. Reusing metadata requires a new generation.
struct alignas(8) Decision {
  Rules source;
  Summary summary{};

  Status check(const Rules& rules) const {
    if (!rules.matches(source) || summary.active != rules.active) {
      return Status::wrong_order;
    }
    const auto& shape = rules.shape;
    if (summary.reserved || summary.nonfinite > summary.active
        || summary.clamped > summary.active - summary.nonfinite
        || (summary.clamped && (!shape.max_value || summary.maximum != shape.max_value))
        || summary.skipped != bool(summary.nonfinite)
        || (summary.skipped && !(shape.flags & AIGPU_OPT_ALLOW_SKIP))) {
      return Status::malformed;
    }
    if (summary.skipped ? summary.first_nonfinite >= rules.cells()
                        : summary.first_nonfinite != UINT64_MAX) {
      return Status::malformed;
    }
    uint64_t finite = summary.active - summary.nonfinite;
    if (!__builtin_isfinite(summary.l1) || !__builtin_isfinite(summary.l2)
        || !__builtin_isfinite(summary.maximum) || summary.maximum < 0
        || summary.maximum > 0x1.fffffep127
        || (shape.max_value && summary.maximum > shape.max_value)
        || (!finite && summary.maximum != 0) || summary.l2 < summary.maximum
        || summary.l1 < summary.maximum || summary.l1 > summary.maximum * finite * (1.0 + 0x1p-44)
        || summary.l2 > summary.l1 * (1.0 + 0x1p-44)) {
      return Status::malformed;
    }
    if (summary.norm != selected_norm(shape, summary)
        || summary.coefficient != (summary.skipped ? 0 : clip(shape, summary.norm))) {
      return Status::malformed;
    }
    return Status::ok;
  }
};

inline Status decide(const Rules& rules, Span<const Partial> partials, Decision& output) {
  Status status = rules.verify();
  if (status == Status::ok) {
    status = partials.check(tiles(rules));
  }
  if (status != Status::ok) {
    return status;
  }
  Decision decision;
  decision.source = rules;
  auto& summary = decision.summary;
  summary.first_nonfinite = UINT64_MAX;
  Total l1;
  Total squares;
  for (size_t i = 0; i < tiles(rules); ++i) {
    const auto& tile = partials[i];
    status = tile.check(rules, i);
    if (status != Status::ok) {
      return status;
    }
    summary.active += tile.active;
    summary.nonfinite += tile.nonfinite;
    summary.clamped += tile.clamped;
    summary.first_nonfinite = kernels::minimum(summary.first_nonfinite, tile.first_nonfinite);
    l1.merge(tile.l1);
    squares.merge(tile.squares);
    summary.maximum = kernels::maximum(summary.maximum, tile.maximum);
  }
  if (summary.nonfinite && !(rules.shape.flags & AIGPU_OPT_ALLOW_SKIP)) {
    return Status::nonfinite;
  }
  summary.l1 = l1.value();
  summary.l2 = __builtin_sqrt(squares.value());
  summary.norm = selected_norm(rules.shape, summary);
  summary.skipped = summary.nonfinite != 0;
  summary.coefficient = summary.skipped ? 0 : clip(rules.shape, summary.norm);
  status = decision.check(rules);
  if (status == Status::ok) {
    output = decision;
  }
  return status;
}

struct alignas(8) Reduce {
  Rules rules;
  Buffer partials;
  Buffer decision;

  size_t elements() const {
    return tiles(rules);
  }

  bool overlaps(Region other) const {
    return rules.table.region().overlaps(other) || partials.region().overlaps(other)
        || decision.region().overlaps(other);
  }

  Status check() const {
    Status status = rules.check();
    if (status == Status::ok) {
      status = records<Partial>(partials, tiles(rules));
    }
    if (status == Status::ok) {
      status = records<Decision>(decision, 1);
    }
    if (status != Status::ok) {
      return status;
    }
    if (decision.region().overlaps(partials.region()) || decision.region().overlaps(rules.table.region())
        || partials.region().overlaps(rules.table.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    if (worker >= workers) {
      return Status::invalid_argument;
    }
    if (worker) {
      return Status::ok;
    }
    Decision result;
    Status status = decide(rules, partials.as<const Partial>(), result);
    if (status == Status::ok) {
      decision.as<Decision>()[0] = result;
      metrics.elements += elements();
    }
    return status;
  }
};

static_assert(sizeof(Partial) == 88 && sizeof(Decision) == 160);
static_assert(sizeof(Scan) == 176 && sizeof(Reduce) == 112);

} // namespace aigpu::dnn::optim

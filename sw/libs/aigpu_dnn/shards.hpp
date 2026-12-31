// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "softmax.hpp"

namespace aigpu::dnn {

/// Each shard carries the exponential total relative to its local maximum.
/// For differentiation it also carries sum(dY * exp(score - max)), or
/// sum(dY) for log probabilities. No intermediate probability tensor is needed.
struct alignas(8) ScoreShard {
  SoftmaxRecord state;
  Total adjoint;
  uint64_t generation = 0;
  uint32_t first = 0;
  uint32_t stop = 0;
  Representation kind = Representation::probability;
  uint8_t differentiated = 0;
  uint8_t reserved[6]{};

  Status check(size_t row, const Selection& selected, kernels::Interval part, double scale,
               float cap, uint64_t expected, Representation mode, bool backward) const {
    if (!generation) {
      return Status::incomplete;
    }
    if (expected != generation || first != part.begin || stop != part.end
        || mode != kind || differentiated != backward) {
      return Status::wrong_order;
    }
    for (uint8_t value : reserved) {
      if (value) {
        return Status::malformed;
      }
    }
    if (!adjoint.valid() || ((!backward || !state.sum.count) && (adjoint.high || adjoint.low))) {
      return Status::malformed;
    }
    return state.check(row, selected.intersect(first, stop), scale, cap);
  }

  Status include(size_t col, double score, float upstream) {
    bool weighted = differentiated && kind == Representation::probability;
    if (weighted && state.sum.count && score > state.sum.maximum) {
      double change = exp(state.sum.maximum - score);
      adjoint.high *= change;
      adjoint.low *= change;
    }
    Status status = state.sum.add(col, score);
    if (status != Status::ok) {
      return status;
    }
    if (differentiated) {
      adjoint.add(weighted ? upstream * exp(score - state.sum.maximum) : upstream);
    }
    return Status::ok;
  }

  Status combine(const ScoreShard& other) {
    if (!other.state.sum.count) {
      return Status::ok;
    }
    if (differentiated) {
      Total contribution = other.adjoint;
      if (kind == Representation::probability && state.sum.count) {
        double delta = state.sum.maximum - other.state.sum.maximum;
        double scale = exp(-__builtin_fabs(delta));
        if (delta < 0) {
          adjoint.high *= scale;
          adjoint.low *= scale;
        } else {
          contribution.high *= scale;
          contribution.low *= scale;
        }
      }
      adjoint.merge(contribution);
      if (!adjoint.valid()) {
        return Status::overflow;
      }
    }
    return state.sum.merge(other.state.sum);
  }

  double correction() const {
    if (!differentiated || !state.sum.count) {
      return 0;
    }
    return kind == Representation::probability ? adjoint.value() / state.sum.mass : adjoint.value();
  }
};

/// The generation disambiguates reuse of a shard array with the same
/// dimensions. Advance it when replacing the data, bias or mask.
struct alignas(8) ScoreStorage {
  Buffer partials;
  Buffer merged;
  uint64_t generation = 0;
  uint32_t parts = 0;
  uint32_t reserved = 0;

  bool overlaps(Region region) const {
    return partials.region().overlaps(region) || merged.region().overlaps(region);
  }

  static Status capacity(size_t rows, size_t cols, size_t pieces, size_t& intermediate,
                         size_t& total) {
    if (!rows || !cols || !pieces || pieces > cols || cols > UINT32_MAX || rows > UINT32_MAX) {
      return Status::invalid_shape;
    }
    size_t final_bytes;
    size_t scratch;
    size_t bytes;
    if (!kernels::checked_mul(rows, sizeof(ScoreShard), final_bytes)
        || !kernels::checked_mul(final_bytes, pieces, scratch)
        || !kernels::checked_add(scratch, final_bytes, bytes)
        || bytes > PTRDIFF_MAX) {
      return Status::overflow;
    }
    intermediate = scratch;
    total = bytes;
    return Status::ok;
  }

  static Status bind(Buffer storage, size_t rows, size_t cols, uint32_t pieces,
                     uint64_t generation, ScoreStorage& result) {
    size_t split;
    size_t total;
    Status status = capacity(rows, cols, pieces, split, total);
    if (status != Status::ok) {
      return status;
    }
    status = storage.check(total, alignof(ScoreShard));
    if (status != Status::ok) {
      return status;
    }
    ScoreStorage slots;
    slots.generation = generation;
    slots.parts = pieces;
    status = storage.subrange(0, split, slots.partials);
    if (status != Status::ok) {
      return status;
    }
    status = storage.subrange(split, total - split, slots.merged);
    if (status == Status::ok) {
      status = slots.check(rows, cols);
    }
    if (status == Status::ok) {
      result = slots;
    }
    return status;
  }

  Status check(size_t rows, size_t cols) const {
    if (!generation || reserved) {
      return Status::invalid_argument;
    }
    size_t split;
    size_t total;
    Status status = capacity(rows, cols, parts, split, total);
    if (status != Status::ok) {
      return status;
    }
    status = partials.check(split, alignof(ScoreShard));
    if (status != Status::ok) {
      return status;
    }
    status = merged.check(total - split, alignof(ScoreShard));
    if (status != Status::ok) {
      return status;
    }
    return partials.region().overlaps(merged.region()) ? Status::overlap : Status::ok;
  }
};

struct alignas(8) ScoreProblem {
  Logits logits;
  Tensor upstream;
  ScoreStorage shards;
  Representation kind = Representation::probability;
  uint8_t reserved[7]{};

  bool backward() const {
    return !upstream.absent();
  }

  size_t pieces() const {
    return static_cast<size_t>(logits.input.rows) * shards.parts;
  }

  bool overlaps(Region region) const {
    return logits.overlaps(region) || upstream.overlaps(region) || shards.overlaps(region);
  }

  bool overlaps(const Tensor& view) const {
    return overlaps(view.data.region()) || overlaps(view.scales.region());
  }

  Status check() const {
    Status status = logits.check();
    if (status != Status::ok) {
      return status;
    }
    status = require_representation(kind, reserved);
    if (status != Status::ok) {
      return status;
    }
    const auto& x = logits.input;
    if (backward()) {
      status = require_shape(upstream, x.rows, x.cols);
      if (status != Status::ok) {
        return status;
      }
    }
    status = shards.check(x.rows, x.cols);
    if (status != Status::ok) {
      return status;
    }
    if (logits.overlaps(shards.partials.region()) || logits.overlaps(shards.merged.region())
        || upstream.overlaps(shards.partials.region()) || upstream.overlaps(shards.merged.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status prepare(const ScoreReader& reader, size_t row, kernels::Interval portion,
                 Selection& selection, ScoreShard& record) const {
    Status status = logits.domain.select(row, logits.input.cols, selection);
    if (status != Status::ok) {
      return status;
    }
    record = {};
    record.generation = shards.generation;
    record.first = static_cast<uint32_t>(portion.begin);
    record.stop = static_cast<uint32_t>(portion.end);
    record.kind = kind;
    record.differentiated = backward();
    record.state.row = static_cast<uint32_t>(row);
    record.state.cap = logits.cap;
    return reader.scale(row, record.state.scale);
  }
};

struct alignas(8) SplitScores {
  ScoreProblem problem;

  Status check() const {
    return problem.check();
  }

  size_t elements() const {
    return 0;
  }

  bool overlaps(Region region) const {
    return problem.overlaps(region);
  }

  Status run(size_t workers, size_t worker, Metrics&) const {
    kernels::Interval tasks;
    Status status = kernels::partition(problem.pieces(), workers, worker, tasks);
    if (status != Status::ok || tasks.begin == tasks.end) {
      return status;
    }
    ScoreReader scores;
    status = ScoreReader::open(problem.logits, scores);
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader upstream;
    if (problem.backward()) {
      status = tensor::Reader::open(problem.upstream, upstream);
      if (status != Status::ok) {
        return status;
      }
    }
    for (size_t task = tasks.begin; task < tasks.end; ++task) {
      ScoreShard record;
      status = evaluate(task, scores, upstream, record);
      if (status != Status::ok) {
        return status;
      }
      problem.shards.partials.as<ScoreShard>()[task] = record;
    }
    return Status::ok;
  }

private:
  Status evaluate(size_t task, const ScoreReader& scores, const tensor::Reader& upstream,
                  ScoreShard& record) const {
    size_t row = task / problem.shards.parts;
    kernels::Interval part;
    Status status = kernels::partition(problem.logits.input.cols, problem.shards.parts,
                                       task % problem.shards.parts, part);
    if (status != Status::ok) {
      return status;
    }
    Selection selected;
    status = problem.prepare(scores, row, part, selected, record);
    if (status != Status::ok) {
      return status;
    }
    selected = selected.intersect(part.begin, part.end);
    if (!problem.backward()) {
      return scores.accumulate(row, record.state.scale, selected, record.state.sum);
    }
    for (size_t col = selected.begin(); col < selected.end(); ++col) {
      if (!selected.includes(col)) {
        continue;
      }
      Score score;
      status = scores.read(row, col, record.state.scale, score);
      if (status != Status::ok) {
        return status;
      }
      float derivative;
      status = upstream.read(row, col, derivative);
      if (status != Status::ok) {
        return status;
      }
      status = record.include(col, score.value, derivative);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

struct alignas(8) MergeScores {
  ScoreProblem problem;
  Buffer state;

  size_t elements() const {
    return 0;
  }

  bool overlaps(Region region) const {
    return problem.overlaps(region) || state.region().overlaps(region);
  }

  Status check() const {
    Status status = problem.check();
    if (status != Status::ok) {
      return status;
    }
    status = records<SoftmaxRecord>(state, problem.logits.input.rows, true);
    if (status != Status::ok) {
      return status;
    }
    return problem.overlaps(state.region()) ? Status::overlap : Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics&) const {
    kernels::Interval rows;
    Status status = kernels::partition(problem.logits.input.rows, workers, worker, rows);
    if (status != Status::ok || rows.begin == rows.end) {
      return status;
    }
    ScoreReader reader;
    status = ScoreReader::open(problem.logits, reader);
    if (status != Status::ok) {
      return status;
    }
    for (size_t row = rows.begin; row < rows.end; ++row) {
      ScoreShard aggregate;
      status = combine(reader, row, aggregate);
      if (status != Status::ok) {
        return status;
      }
      problem.shards.merged.as<ScoreShard>()[row] = aggregate;
      if (!state.absent()) {
        state.as<SoftmaxRecord>()[row] = aggregate.state;
      }
    }
    return Status::ok;
  }

private:
  Status combine(const ScoreReader& reader, size_t row, ScoreShard& aggregate) const {
    Selection selected;
    size_t width = problem.logits.input.cols;
    Status status = problem.prepare(reader, row, {0, width}, selected, aggregate);
    if (status != Status::ok) {
      return status;
    }
    auto pieces = problem.shards.partials.as<const ScoreShard>();
    for (uint32_t part = 0; part < problem.shards.parts; ++part) {
      kernels::Interval slice;
      status = kernels::partition(width, problem.shards.parts, part, slice);
      if (status != Status::ok) {
        return status;
      }
      const auto& piece = pieces[row * problem.shards.parts + part];
      status = piece.check(row, selected, slice, aggregate.state.scale, aggregate.state.cap,
                           problem.shards.generation, problem.kind, problem.backward());
      if (status != Status::ok) {
        return status;
      }
      status = aggregate.combine(piece);
      if (status != Status::ok) {
        return status;
      }
    }
    return aggregate.state.sum.check();
  }
};

/// Emit complete packing chunks across all workers. A worker spanning the
/// middle of a row only needs that row's merged distribution and adjoint.
struct alignas(8) ApplyScores {
  ScoreProblem problem;
  Tensor output;
  Tensor d_bias;

  tensor::Destinations<2> targets() const {
    return {{&output, &d_bias}};
  }

  size_t elements() const {
    return targets().elements();
  }

  bool overlaps(Region region) const {
    return problem.overlaps(region) || targets().overlaps(region);
  }

  Status check() const {
    Status status = problem.check();
    if (status != Status::ok) {
      return status;
    }
    if (output.layout != Layout::row_major) {
      return Status::invalid_layout;
    }
    status = targets().check(problem.logits.input.rows, problem.logits.input.cols);
    if (status != Status::ok) {
      return status;
    }
    if (!d_bias.absent() && (!problem.backward() ||
        (problem.logits.bias.absent() && problem.logits.column_bias.absent()))) {
      return Status::invalid_argument;
    }
    if (problem.overlaps(output) || problem.overlaps(d_bias)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    ScoreReader scores;
    Status status = ScoreReader::open(problem.logits, scores);
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader upstream;
    if (problem.backward()) {
      status = tensor::Reader::open(problem.upstream, upstream);
      if (status != Status::ok) {
        return status;
      }
    }
    Selection selected;
    Distribution distribution;
    double adjoint = 0;
    size_t loaded = SIZE_MAX;
    return targets().assign(workers, worker, metrics, [&](size_t row, size_t col, float* values) {
      if (row != loaded) {
        Status result = load(row, scores, selected, distribution, adjoint);
        if (result != Status::ok) {
          return result;
        }
        loaded = row;
      }
      if (!selected.includes(col)) {
        values[0] = 0;
        values[1] = 0;
        return Status::ok;
      }
      Score score;
      Status result = scores.read(row, col, distribution.state.scale, score);
      if (result != Status::ok) {
        return result;
      }
      if (!problem.backward()) {
        double value = problem.kind == Representation::probability
                     ? distribution.probability(score.value)
                     : distribution.log_probability(score.value);
        return narrow(value, values[0]);
      }
      float dy;
      result = upstream.read(row, col, dy);
      if (result != Status::ok) {
        return result;
      }
      return softmax_derivative(problem.kind, distribution, score, dy, adjoint,
                                values[0], d_bias.absent() ? nullptr : &values[1]);
    });
  }

private:
  Status load(size_t row, const ScoreReader& reader, Selection& selected,
              Distribution& distribution, double& adjoint) const {
    double scale;
    Status status = reader.scale(row, scale);
    if (status != Status::ok) {
      return status;
    }
    status = problem.logits.domain.select(row, output.cols, selected);
    if (status != Status::ok) {
      return status;
    }
    const auto& shard = problem.shards.merged.as<const ScoreShard>()[row];
    status = shard.check(row, selected, {0, output.cols}, scale, problem.logits.cap,
                         problem.shards.generation, problem.kind, problem.backward());
    if (status != Status::ok) {
      return status;
    }
    distribution.set(shard.state);
    adjoint = shard.correction();
    return Status::ok;
  }
};

using ShardLaunch = tensor::Launch<SplitScores>;
using MergeLaunch = tensor::Launch<MergeScores>;
using ApplyLaunch = tensor::Launch<ApplyScores>;

static_assert(sizeof(ScoreShard) == 80 && sizeof(ScoreStorage) == 48);
static_assert(sizeof(ScoreProblem) == 328 && sizeof(ShardLaunch) == 368);
static_assert(sizeof(MergeLaunch) == 384 && sizeof(ApplyLaunch) == 496);

} // namespace aigpu::dnn

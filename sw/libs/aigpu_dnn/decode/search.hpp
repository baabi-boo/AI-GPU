// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "beam.hpp"

namespace aigpu::dnn::decode {

namespace detail {

inline Status greedy(const Sequence& batch) {
  uint32_t previous = batch.config.blank;
  Total score;
  size_t count = 0;
  auto result = batch.transcript(0);
  for (size_t t = 0; t < batch.target.frames; ++t) {
    Emission row = batch.emission(t);
    Normalizer norm;
    Status status = batch.analyze(t, row, norm);
    if (status != Status::ok) {
      return status;
    }
    uint32_t best = norm.column;
    if (row.kind != AIGPU_CTC_LOGITS) {
      for (size_t i = 1; i < row.classes; ++i) {
        if (row.scores[i] > row.scores[best]) {
          best = static_cast<uint32_t>(i);
        }
      }
    }
    score.merge(norm.log_probability(row, best));
    if (best != batch.config.blank && best != previous) {
      result.labels[count++] = best;
    }
    previous = best;
  }
  result.store(count, score);
  return score.valid() ? Status::ok : Status::overflow;
}

inline Status reference(const Sequence& batch) {
  const auto& target = batch.target;
  auto result = batch.transcript(0);
  for (size_t t = 0; t < target.frames; ++t) {
    Normalizer norm;
    Status status = batch.analyze(t, batch.emission(t), norm);
    if (status != Status::ok) {
      return status;
    }
  }
  if (target.minimum_frames() > target.frames) {
    result.discard();
    return batch.model.has(AIGPU_DECODE_ALLOW_MISSING) ? Status::ok : Status::rejected;
  }
  for (size_t i = 0; i < target.length; ++i) {
    result.labels[i] = target.labels[i];
  }
  result.store(target.length, {});
  return Status::ok;
}

struct Search {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& model) {
    return model.config.batches;
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    for (size_t b = range.begin; b < range.end; ++b) {
      Sequence batch(data, b);
      Status status = batch.open();
      if (status == Status::ok) {
        if (data.model.prefix()) {
          status = BeamSearch(batch).run();
        } else {
          status = data.model.forced() ? reference(batch) : greedy(batch);
        }
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace detail

using Search = batch::Pass<Model, detail::Search>;

} // namespace aigpu::dnn::decode

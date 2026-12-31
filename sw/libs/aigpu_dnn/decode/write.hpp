// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "alignment.hpp"
#include "search.hpp"

namespace aigpu::dnn::decode {

inline bool integer(size_t slot) {
  return slot == Counts || slot == Lengths || slot == Labels
      || slot == Alignment || slot == Starts || slot == Stops;
}

namespace detail {

/// Integer output words occupy four transport bytes apiece. Preserve
/// all 32 bits, including class IDs not exactly representable as FP32.
class Output {
public:
  Output(const Data& data, Metrics& metrics)
      : data_(data), metrics_(metrics) {}

  Status index(size_t plane, size_t i, size_t value) const {
    if (!integer(plane) || value > UINT32_MAX) {
      return Status::invalid_argument;
    }
    auto words = data_.planes[plane].as<float>();
    if (i >= words.size || !words.data) {
      return Status::insufficient_storage;
    }
    uint32_t encoded = static_cast<uint32_t>(value);
    __builtin_memcpy(words.data + i, &encoded, sizeof(encoded));
    ++metrics_.elements;
    return Status::ok;
  }

  Status real(size_t plane, size_t i, double value) const {
    return data_.write(plane, i, value, metrics_);
  }

  Status frame(size_t i, uint32_t symbol, double value) const {
    Status status = index(Alignment, i, symbol);
    return status == Status::ok ? real(FrameScores, i, value) : status;
  }

private:
  const Data& data_;
  Metrics& metrics_;
};

/// A backward walk needs markers only for the active chunk. Each
/// nonblank state emits exactly one start and one exclusive stop.
inline Status traceback(const Trellis& graph, size_t state, size_t base, const Output& output) {
  const auto& batch = graph.batch;
  size_t end = batch.target.frames;
  size_t following = graph.states();
  while (end) {
    size_t begin = ((end - 1) / batch.config.stride) * batch.config.stride;
    Status status = graph.replay(begin, end);
    if (status != Status::ok) {
      return status;
    }
    while (end > begin) {
      size_t time = --end;
      double step = graph.markers(time - begin)[state];
      if (!(step == 0 || step == 1 || step == 2) || step > state) {
        return Status::malformed;
      }
      Normalizer norm;
      status = batch.restore(time, norm);
      if (status != Status::ok) {
        return status;
      }
      uint32_t symbol = graph.symbol(state);
      Total emission = norm.log_probability(batch.emission(time), symbol);
      status = output.frame(base + time, symbol, emission.value());
      if (state & 1) {
        size_t slot = base + state / 2;
        if (status == Status::ok && following != state) {
          status = output.index(Stops, slot, time + 1);
        }
        if (status == Status::ok && step != 0) {
          status = output.index(Starts, slot, time);
        }
      }
      if (status != Status::ok) {
        return status;
      }
      following = state;
      state -= static_cast<size_t>(step);
    }
  }
  return state == 0 ? Status::ok : Status::malformed;
}

inline Status emit(const Sequence& batch, size_t rank, const Output& output, bool& present) {
  const auto& c = batch.config;
  Transcript text = batch.transcript(rank);
  size_t length;
  Total score;
  Status status = text.read(batch.target.frames, c, present, length, score);
  if (status != Status::ok) {
    return status;
  }
  if (batch.model.forced() && present && length != batch.target.length) {
    return Status::malformed;
  }
  size_t index = batch.index(rank);
  size_t base = index * c.tokens;
  AlignmentScore summary;
  if (batch.model.align() && present) {
    Trellis graph{batch, text, length};
    status = summary.compute(graph);
    if (status != Status::ok) {
      return status;
    }
    if (!summary.viterbi.reachable()) {
      if (!batch.model.has(AIGPU_DECODE_ALLOW_MISSING)) {
        return Status::rejected;
      }
      length = 0;
      present = false;
      score = {};
    } else {
      status = traceback(graph, summary.last, base, output);
      if (status != Status::ok) {
        return status;
      }
      if (batch.model.forced()) {
        score = summary.viterbi.log;
      }
    }
  }

  status = output.index(Lengths, index, length);
  if (status == Status::ok) {
    status = output.real(Rank, index, score.value());
  }
  if (status == Status::ok && batch.model.align()) {
    double viterbi = present ? summary.viterbi.log.value() : 0;
    double likelihood = present ? summary.likelihood.log.value() : 0;
    status = output.real(Viterbi, index, viterbi);
    if (status == Status::ok) {
      status = output.real(Likelihood, index, likelihood);
    }
  }
  if (status != Status::ok) {
    return status;
  }
  for (size_t i = 0; i < c.tokens; ++i) {
    size_t at = base + i;
    uint32_t symbol = i < length ? text.at(i) : c.blank;
    status = output.index(Labels, at, symbol);
    if (batch.model.align() && status == Status::ok) {
      if (!present || i >= batch.target.frames) {
        status = output.frame(at, c.blank, 0);
      }
      if (i >= length && status == Status::ok) {
        status = output.index(Starts, at, 0);
        if (status == Status::ok) {
          status = output.index(Stops, at, 0);
        }
      }
    }
    if (status != Status::ok) {
      return status;
    }
  }
  return Status::ok;
}

struct Write {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& model) {
    return model.config.batches;
  }

  static size_t elements(const Model& model) {
    size_t total = 0;
    for (size_t i = Model::outputs; i < Model::inputs; ++i) {
      total += model.count(i);
    }
    return total;
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    Output output(data, metrics);
    for (size_t b = range.begin; b < range.end; ++b) {
      Sequence batch(data, b);
      Status status = batch.open();
      if (status != Status::ok) {
        return status;
      }
      size_t count = 0;
      for (size_t i = 0; i < batch.config.paths; ++i) {
        bool present = false;
        status = emit(batch, i, output, present);
        if (status != Status::ok) {
          return status;
        }
        if (present && count++ != i) {
          return Status::malformed;
        }
      }
      status = output.index(Counts, b, count);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace detail

using Write = batch::Pass<Model, detail::Write>;

} // namespace aigpu::dnn::decode

// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../ctc/row.hpp"

namespace aigpu::dnn::decode {

using Config = aigpu_decode_shape;
using Arrays = aigpu_decode_arrays;
using Sizes = aigpu_decode_sizes;
using kernels::Interval;
using ctc::Emission;
using ctc::Normalizer;
using ctc::Path;
using ctc::Paths;
using ctc::volume;

enum Slot : size_t {
  Trie,
  Active,
  Pending,
  Links,
  Leaders,
  Shortlist,
  Normalizers,
  Records,
  Transcripts,
  Checkpoints,
  Scores,
  Markers,
  Counts,
  Lengths,
  Labels,
  Rank,
  Alignment,
  FrameScores,
  Starts,
  Stops,
  Viterbi,
  Likelihood,
  Emissions,
  Bias,
  Transition,
  InputLengths,
  References,
  ReferenceLengths,
  First,
  Stop,
  SlotCount
};

struct alignas(8) Model : ctc::IndexedSchema<Counts, 10, 3, 5> {
  Config config{};
  static constexpr size_t node_words = 6;
  static constexpr size_t candidate_words = 8;
  static constexpr size_t record_words = 3;

  bool has(uint32_t flags) const {
    return (config.flags & flags) != 0;
  }

  bool prefix() const {
    return config.method == AIGPU_DECODE_PREFIX;
  }

  bool forced() const {
    return config.method == AIGPU_DECODE_FORCED;
  }

  bool align() const {
    return has(AIGPU_DECODE_TIMESTAMPS);
  }

  size_t checkpoints() const {
    return config.stride ? kernels::ceil_div(config.tokens, config.stride) : 0;
  }

  size_t states() const {
    size_t bound = forced() ? kernels::minimum(config.tokens, config.targets) : config.tokens;
    return align() ? bound * 2 + 1 : 0;
  }

  size_t nodes() const {
    // New trie edges are interned only after beam pruning. Numeric
    // node IDs therefore fit exactly in a binary64 word.
    return prefix() ? size_t(config.tokens) * config.beam + 1 : 0;
  }

  size_t rows() const {
    return volume(config.batches, config.paths);
  }

  size_t count(size_t slot) const {
    const auto& c = config;
    size_t b = c.batches;
    size_t t = c.tokens;
    size_t n = c.paths;
    switch (slot) {
    case Trie:
      return volume(b, nodes(), node_words);
    case Active:
    case Pending:
    case Leaders:
      return volume(b, c.beam, candidate_words);
    case Links:
      return volume(b, c.beam, 2);
    case Shortlist:
      return volume(b, c.top, candidate_words);
    case Normalizers:
      return align() && c.kind == AIGPU_CTC_LOGITS ? volume(b, t, 4) : 0;
    case Records:
      return volume(b, n, record_words);
    case Transcripts:
      return volume(b, n, t);
    case Checkpoints:
      return volume(b, checkpoints(), states(), 2);
    case Scores:
      return volume(b, states(), 8);
    case Markers:
      return volume(b, c.stride, states());
    case Counts:
    case InputLengths:
      return b;
    case Lengths:
    case Rank:
      return rows();
    case Labels:
      return volume(b, n, t);
    case Alignment:
    case FrameScores:
    case Starts:
    case Stops:
      return align() ? volume(b, n, t) : 0;
    case Viterbi:
    case Likelihood:
      return align() ? rows() : 0;
    case Emissions:
      return volume(b, t, c.classes);
    case Bias:
      return has(AIGPU_DECODE_BIAS) ? c.classes : 0;
    case Transition:
      return has(AIGPU_DECODE_TRANSITION) ? volume(c.classes, c.classes) : 0;
    case References:
      return volume(b, c.targets);
    case ReferenceLengths:
      return forced() ? b : 0;
    case First:
    case Stop:
      return has(AIGPU_DECODE_WINDOWS) ? volume(b, c.targets) : 0;
    default:
      return 0;
    }
  }

  Status check() const {
    const auto& c = config;
    if (!c.batches || !c.tokens || !c.classes || c.blank >= c.classes || !c.paths) {
      return Status::invalid_shape;
    }
    if (c.method > AIGPU_DECODE_FORCED || c.kind > AIGPU_CTC_LOG_PROBS || c.flags > 31) {
      return Status::unsupported;
    }
    Status status = ctc::score_options(c.kind, has(AIGPU_DECODE_BIAS), c.scale, c.cap);
    if (status != Status::ok) {
      return status;
    }
    if (!kernels::finite(c.bonus) || !kernels::finite(c.threshold)) {
      return Status::nonfinite;
    }
    if (c.stride > c.tokens || align() != (c.stride != 0) || (forced() && !align())
        || (!forced() && (c.targets || has(AIGPU_DECODE_WINDOWS | AIGPU_DECODE_ALLOW_MISSING)))) {
      return Status::invalid_argument;
    }
    if (prefix()) {
      if (c.paths > c.beam || c.beam > 65535 || c.top >= c.classes || c.threshold < 0) {
        return Status::invalid_argument;
      }
    } else if (c.paths != 1 || c.beam || c.top || has(AIGPU_DECODE_TRANSITION)
               || c.bonus || c.threshold) {
      return Status::invalid_argument;
    }
    size_t size;
    if (!kernels::checked_mul(c.tokens, c.beam, size) || !kernels::checked_add(size, 1, size)
        || (align() && (!kernels::checked_mul(c.tokens, 2, size)
            || !kernels::checked_add(size, 1, size)))) {
      return Status::overflow;
    }
    for (size_t i = 0; i < slots; ++i) {
      if (count(i) == SIZE_MAX) {
        return Status::overflow;
      }
    }
    return Status::ok;
  }
};

using Plan = batch::Layout<Model>;
using Data = batch::Frame<Model>;

static_assert(Model::outputs == Counts && Model::inputs == Emissions
              && Model::controls == InputLengths && Model::slots == SlotCount);
static_assert(sizeof(Config) == 64 && sizeof(Model) == 64);
static_assert(sizeof(Data) == sizeof(Model) + Model::slots * 16);
static_assert(sizeof(Sizes) == 104 && sizeof(Arrays) == sizeof(void*) * 18);

} // namespace aigpu::dnn::decode

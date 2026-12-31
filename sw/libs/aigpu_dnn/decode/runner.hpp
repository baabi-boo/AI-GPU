// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "write.hpp"
#include "../ctc/indexed.hpp"

#include <cstring>

namespace aigpu::dnn::decode {

using batch::Invocation;
using batch::Stage;

inline Invocation invocation(const Search& pass) {
  return {"aigpu_decode_search", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Write& pass) {
  return {"aigpu_decode_write", pass.tasks(), Stage::reduce};
}

struct Interface {
  using Arrays = aigpu_decode_arrays;
  using Sizes = aigpu_decode_sizes;

  static void describe(const Model& model, const Plan& layout, Sizes& sizes) {
    sizes.score_elements = model.count(Emissions);
    sizes.target_elements = model.count(References);
    sizes.row_elements = model.count(Lengths);
    sizes.path_elements = model.count(Labels);
    sizes.trie_nodes = model.nodes();
    sizes.states = model.states();
    sizes.checkpoint_rows = model.checkpoints();
    sizes.search_bytes = layout.section(Normalizers).offset;
    sizes.candidate_bytes = layout.section(Checkpoints).offset - sizes.search_bytes;
    sizes.traceback_bytes = layout.workspace() - layout.section(Checkpoints).offset;
  }

  static batch::Arguments<Model> arguments(const Arrays& a) {
    // Binding compares addresses and byte lengths only. No floating
    // point access is performed on a caller's uint32_t output.
    auto address = [](uint32_t* p) {
      return reinterpret_cast<float*>(p);
    };
    return {{address(a.counts), address(a.lengths), address(a.labels), a.rank_scores,
             address(a.alignment), a.frame_scores, address(a.starts), address(a.stops),
             a.viterbi, a.likelihood},
            {a.scores, a.bias, a.transition},
            {ctc::bytes(a.input_lengths), ctc::bytes(a.targets), ctc::bytes(a.target_lengths),
             ctc::bytes(a.first), ctc::bytes(a.stop)}};
  }

  template <typename Backend>
  static batch::Outcome evaluate(Backend& backend, const Data& data) {
    return batch::program<detail::Search, detail::Write>(backend, data);
  }

private:
  friend class ctc::Indexed<Model, Interface>;

  static Status publish(const batch::Binding<Model>& bound, Buffer staging, const Arrays& a) {
    const auto& layout = bound.layout();
    const auto& c = layout.model().config;
    auto outputs = arguments(a);
    auto values = staging.as<const float>();
    if (!layout.ready() || staging.bytes != layout.staging() || !values.data) {
      return Status::invalid_shape;
    }
    for (size_t i = Model::outputs; i < Model::inputs; ++i) {
      auto section = layout.section(i);
      size_t start = (section.offset - layout.workspace()) / sizeof(float);
      for (size_t j = 0; j < section.bytes / sizeof(float); ++j) {
        if (integer(i)) {
          uint32_t value;
          std::memcpy(&value, values.data + start + j, sizeof(value));
          if ((i == Counts && value > c.paths)
              || ((i == Labels || i == Alignment) && value >= c.classes)
              || ((i == Starts || i == Stops || i == Lengths) && value > c.tokens)) {
            return Status::malformed;
          }
        } else if (!kernels::finite(values[start + j])) {
          return Status::nonfinite;
        }
      }
    }
    for (size_t i = Model::outputs; i < Model::inputs; ++i) {
      auto part = layout.section(i);
      if (part.bytes) {
        const float* first = values.data + (part.offset - layout.workspace()) / sizeof(float);
        std::memcpy(outputs.results[i - Model::outputs], first, part.bytes);
      }
    }
    return Status::ok;
  }
};

using Bridge = ctc::Indexed<Model, Interface>;

} // namespace aigpu::dnn::decode

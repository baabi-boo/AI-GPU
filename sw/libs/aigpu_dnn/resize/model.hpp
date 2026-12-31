// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "geometry.hpp"

namespace aigpu::dnn::resize {

enum Scratch : size_t {
  Rows,
  Weights,
  Columns,
  First,
  Second,
  Raw,
  ScratchCount
};

struct Model : spatial::ImageProblem<Config, AIGPU_RESIZE_COUNT, ScratchCount> {
  bool inverse() const {
    return wants(AIGPU_RESIZE_X);
  }

  bool parameters() const {
    return wants(AIGPU_RESIZE_GAIN) || wants(AIGPU_RESIZE_BIAS);
  }

  Geometry geometry() const {
    Geometry g;
    Geometry::describe(config, g);
    return g;
  }

  size_t operand_count(size_t operand) const {
    switch (operand) {
    case AIGPU_RESIZE_X:
      return input_size();
    case AIGPU_RESIZE_GAIN:
    case AIGPU_RESIZE_BIAS:
      return config.shape.channels;
    default:
      return 0;
    }
  }

  size_t count(size_t slot) const {
    switch (slot) {
    case Rows:
      return 2 * geometry().rows;
    case Weights:
      return geometry().weights;
    case Columns:
      return inverse() ? 2 * geometry().columns : 0;
    case First:
    case Second:
      return config.shape.rank > slot - First + 1 ? planes() * geometry().path[slot - First].target : 0;
    case Raw:
      return wants(AIGPU_RESIZE_GAIN) ? output_size() : 0;
    case Result:
      return output_size();
    case Upstream:
      return upstream_size();
    case Enabled:
      return flag(AIGPU_RESIZE_ENABLED) ? config.shape.batches * pixels(config.shape.output) : 0;
    default:
      return extent(*this, slot);
    }
  }

  Status check() const {
    constexpr uint32_t allowed = AIGPU_RESIZE_CHANNEL_LAST | AIGPU_RESIZE_ENABLED
                               | AIGPU_RESIZE_ALIGN_CORNERS | AIGPU_RESIZE_ANTIALIAS;
    Status status = flags(allowed);
    if (status != Status::ok) {
      return status;
    }
    if (config.mode > AIGPU_RESIZE_LANCZOS3) {
      return Status::unsupported;
    }
    bool aligned = flag(AIGPU_RESIZE_ALIGN_CORNERS);
    bool aa = flag(AIGPU_RESIZE_ANTIALIAS);
    if ((aligned && aa) || ((aa || aligned) && config.mode <= AIGPU_RESIZE_NEAREST_EXACT)) {
      return Status::invalid_argument;
    }
    Geometry g;
    return Geometry::describe(config, g);
  }

  void extents(const batch::Layout<Model>& layout, Sizes& sizes) const {
    auto g = geometry();
    for (size_t d = 0; d < spatial::dimensions; ++d) {
      sizes.order[d] = d < g.rank ? g.path[d].axis : UINT32_MAX;
    }
    sizes.filter_bytes = layout.section(Rows).bytes + layout.section(Weights).bytes;
    sizes.inverse_bytes = layout.section(Columns).bytes;
    sizes.intermediate_bytes = layout.section(First).bytes + layout.section(Second).bytes;
  }
};

using Plan = batch::Layout<Model>;
using Data = batch::Frame<Model>;
static_assert(sizeof(Model) == 56);
static_assert(sizeof(Data) == sizeof(Model) + 16 * Model::slots);

} // namespace aigpu::dnn::resize

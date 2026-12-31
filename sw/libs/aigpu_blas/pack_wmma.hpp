// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "panel.hpp"

#include <vector>

namespace aigpu::blas::wmma {

using Words = std::vector<uint32_t>;

Status combine(PanelInfo left, PanelInfo right, Problem& problem, float& tensor_scale);

/// Immutable host-side upload data. Device storage and lifetime belong to the caller.
class Panel {
public:
  /// Build one reusable panel from already encoded logical data.
  static Status from_planes(Side side, quant::Input input, Policy policy, Panel& output);

  /// Quantize directly from a float matrix before padding and optional sparsification.
  static Status from_float(Side side, kernels::Matrix<const float> input,
                           quant::Specification spec, Policy policy, Panel& output);

  const Words& values() const & {
    return values_;
  }

  const Words& scales() const & {
    return scales_;
  }

  const Words& selectors() const & {
    return selectors_;
  }

  Status describe(PanelInfo& info) const;

  Pruning pruning() const {
    return pruning_;
  }

  Side side() const {
    return map_.info.side;
  }

  size_t lines() const {
    return map_.info.lines;
  }

  size_t depth() const {
    return map_.info.depth;
  }

  Policy policy() const {
    return map_.info.policy;
  }

  quant::Specification spec() const {
    return map_.info.spec();
  }

  /// Extract the actual uploaded logical lane, including zeros from pruning.
  Status get(size_t line, size_t k, float& value) const;

  /// Expose the per-quartet membership mask in logical K order.
  Status mask(size_t line, size_t group, uint8_t& selected) const;

private:
  bool consistent() const;

  PanelMap map_{};
  Words values_;
  Words scales_;
  Words selectors_;
  Pruning pruning_{};
};

/// Check pairing and return the device problem plus final tensor-scale product.
Status combine(const Panel& left, const Panel& right, Problem& problem, float& tensor_scale);

} // namespace aigpu::blas::wmma
